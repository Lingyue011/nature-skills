"""Audit or normalize native Word three-line tables in a staged DOCX.

Exit 0 for a passing audit or validated output, 1 for formatting findings or an
unsupported equation, and 2 for input/runtime errors. Apply always makes a backup.
"""

import argparse
from copy import deepcopy
from pathlib import Path
import re
import shutil
import sys

from lxml import etree as E

from audit_docx_health import (
    NOTE, atomic_package, location, q, read_package, regex_arg, report, serialize, signature,
    table_kind, table_inventory, table_issues, table_regions, xml, xp,
)

STORIES = re.compile(r"word/(?:document|header\d+|footer\d+|footnotes|endnotes)\.xml$")
RUN_ORDER = ("rStyle", "rFonts", "b", "bCs", "i", "iCs", "caps", "smallCaps", "strike",
             "dstrike", "outline", "shadow", "emboss", "imprint", "noProof", "snapToGrid",
             "vanish", "webHidden", "color", "spacing", "w", "kern", "position", "sz",
             "szCs", "highlight", "u", "effect", "bdr", "shd", "fitText", "vertAlign",
             "rtl", "cs", "em", "lang", "eastAsianLayout", "specVanish", "oMath", "rPrChange")
TABLE_ORDER = ("tblStyle", "tblpPr", "tblOverlap", "bidiVisual", "tblStyleRowBandSize",
               "tblStyleColBandSize", "tblW", "jc", "tblCellSpacing", "tblInd",
               "tblBorders", "shd", "tblLayout", "tblCellMar", "tblLook",
               "tblCaption", "tblDescription", "tblPrChange")
ROW_ORDER = ("cnfStyle", "divId", "gridBefore", "gridAfter", "wBefore", "wAfter",
             "cantSplit", "trHeight", "tblHeader", "tblCellSpacing", "jc", "hidden", "trPrChange")
CELL_ORDER = ("cnfStyle", "tcW", "gridSpan", "hMerge", "vMerge", "tcBorders", "shd",
              "noWrap", "tcMar", "textDirection", "tcFitText", "vAlign", "hideMark",
              "headers", "cellIns", "cellDel", "cellMerge", "tcPrChange")
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


class UnsupportedMath(ValueError):
    pass


def ordered(parent, tag, order):
    node = parent.find(q("w", tag))
    if node is not None:
        return node
    rank = {q("w", name): n for n, name in enumerate(order)}
    node = E.Element(q("w", tag))
    index = next((i for i, child in enumerate(parent)
                  if rank.get(child.tag, len(order)) > rank[node.tag]), len(parent))
    parent.insert(index, node)
    return node


def properties(node, tag):
    result = node.find(q("w", tag))
    if result is None:
        result = E.Element(q("w", tag))
        node.insert(0 if tag != "trPr" or node.find(q("w", "tblPrEx")) is None else 1, result)
    return result


def format_run(run, font, size):
    props = properties(run, "rPr")
    fonts = ordered(props, "rFonts", RUN_ORDER)
    fonts.attrib.clear()
    for tag in ("ascii", "hAnsi", "eastAsia", "cs"):
        fonts.set(q("w", tag), font)
    for tag in ("sz", "szCs"):
        ordered(props, tag, RUN_ORDER).set(q("w", "val"), str(size))


def linearize(node, alignment=None):
    """Preserve simple OMML runs and one level of native super/subscripts."""
    kind = E.QName(node).localname
    if kind == "r" and node.tag == q("m", "r"):
        if any(child.tag not in {q("m", "rPr"), q("w", "rPr"), q("m", "t")} for child in node):
            raise UnsupportedMath("non-text math run")
        math_props = node.find(q("m", "rPr"))
        if math_props is not None and any(E.QName(child).localname not in ("sty", "nor") for child in math_props):
            raise UnsupportedMath("special math script or layout requires author conversion")
        run = E.Element(q("w", "r"))
        props = node.find(q("w", "rPr"))
        if props is not None:
            run.append(deepcopy(props))
        native = properties(run, "rPr")
        if math_props is not None:
            style = math_props.find(q("m", "sty"))
            value = style.get(q("m", "val")) if style is not None else "i"
            for tag, enabled in (("i", value in ("i", "bi")), ("b", value in ("b", "bi"))):
                if style is not None or enabled and math_props.find(q("m", "nor")) is None:
                    ordered(native, tag, RUN_ORDER).set(q("w", "val"), "1" if enabled else "0")
        if alignment:
            ordered(native, "vertAlign", RUN_ORDER).set(q("w", "val"), alignment)
        for text in node.findall(q("m", "t")):
            item = E.SubElement(run, q("w", "t"))
            item.set(XML_SPACE, "preserve")
            item.text = text.text
        return [run]
    if kind in ("sSub", "sSup", "sSubSup") and alignment is None:
        expected = {"sSub": ["e", "sub"], "sSup": ["e", "sup"], "sSubSup": ["e", "sub", "sup"]}[kind]
        children = [child for child in node if child.tag != q("m", kind + "Pr")]
        if [child.tag for child in children] != [q("m", tag) for tag in expected]:
            raise UnsupportedMath(f"unexpected {kind} structure")
        return [run for child, tag in zip(children, expected)
                for run in linearize(child, {"sub": "subscript", "sup": "superscript"}.get(tag))]
    if kind in ("oMath", "oMathPara", "e", "sub", "sup") and node.tag == q("m", kind):
        return [run for child in node if child.tag != q("m", "oMathParaPr")
                for run in linearize(child, alignment)]
    raise UnsupportedMath(f"{kind} requires a reviewed native-text conversion")


def convert_math(region, label):
    for node in xp(region, ".//m:oMathPara | .//m:oMath[not(ancestor::m:oMathPara)]"):
        parent = node.getparent()
        if parent.tag != q("w", "p"):
            raise UnsupportedMath(f"{label} {location(node)}: math is outside a regular paragraph")
        try:
            runs = linearize(node)
        except UnsupportedMath as error:
            raise UnsupportedMath(f"{label} {location(node)}: {error}") from error
        if not runs:
            raise UnsupportedMath(f"{label} {location(node)}: equation has no transferable text")
        for run in runs:
            node.addprevious(run)
        parent.remove(node)


def border(parent, tag, size):
    elm = E.SubElement(parent, q("w", tag))
    elm.set(q("w", "val"), "single" if size else "nil")
    if size:
        elm.set(q("w", "sz"), str(size))
        elm.set(q("w", "color"), "000000")


def set_shading(props, order):
    shade = ordered(props, "shd", order)
    shade.attrib.clear()
    shade.set(q("w", "val"), "nil")


def format_table(table):
    props = properties(table, "tblPr")
    borders = ordered(props, "tblBorders", TABLE_ORDER)
    for child in list(borders):
        borders.remove(child)
    for name, width in (("top", 12), ("left", 0), ("bottom", 12),
                        ("right", 0), ("insideH", 0), ("insideV", 0)):
        border(borders, name, width)
    set_shading(props, TABLE_ORDER)
    rows = xp(table, "./w:tr")
    headers = [row for row in rows if xp(row, "./w:trPr/w:tblHeader[not(@w:val='0' or @w:val='false' or @w:val='off')]")]
    header = headers[-1] if headers else next(iter(rows), None)
    if headers and rows[:len(headers)] != headers:
        raise ValueError(f"{location(table)}: repeated header rows must be contiguous from the top")
    for row in rows:
        if row.find(q("w", "tblPrEx")) is not None:
            raise ValueError(f"{location(row)}: row table-property exception requires review")
        row_props = properties(row, "trPr")
        ordered(row_props, "cantSplit", ROW_ORDER).set(q("w", "val"), "1")
        for cell in xp(row, "./w:tc"):
            cp = properties(cell, "tcPr")
            cell_borders = ordered(cp, "tcBorders", CELL_ORDER)
            for child in list(cell_borders):
                cell_borders.remove(child)
            for name in ("left", "bottom", "right", "insideH", "insideV", "tl2br", "tr2bl"):
                if name == "bottom" and row is rows[-1]:
                    continue
                border(cell_borders, name, 6 if name == "bottom" and row is header else 0)
            set_shading(cp, CELL_ORDER)


def border_issues(root):
    w = lambda tag: q("w", tag)
    for number, table in enumerate(xp(root, ".//w:tbl"), 1):
        if table_kind(table) == "equation_container":
            continue
        for edge, expected in (("top", "12"), ("bottom", "12"), ("left", "nil"),
                               ("right", "nil"), ("insideH", "nil"), ("insideV", "nil")):
            attr = "val" if expected == "nil" else "sz"
            if xp(table, f"./w:tblPr/w:tblBorders/w:{edge}/@w:{attr}") != [expected]:
                yield f"table {number}: {edge} border expected {expected}"
        rows = xp(table, "./w:tr")
        headers = [row for row in rows if xp(row, "./w:trPr/w:tblHeader[not(@w:val='0' or @w:val='false' or @w:val='off')]")]
        if rows:
            header = headers[-1] if headers else rows[0]
            if header is not rows[-1] and any(edge.get(w("sz")) != "6" or edge.get(w("val")) != "single"
                                               for edge in xp(header, "./w:tc/w:tcPr/w:tcBorders/w:bottom")):
                yield f"table {number}: header rule must be 0.75 pt"
            if header is not rows[-1] and len(xp(header, "./w:tc/w:tcPr/w:tcBorders/w:bottom")) != len(xp(header, "./w:tc")):
                yield f"table {number}: missing header rule"
        for elm in xp(table, "./w:tblPr/w:shd | ./w:tr/w:tc/w:tcPr/w:shd"):
            if elm.get(w("val")) != "nil" or elm.get(w("fill")) not in (None, "auto"):
                yield f"table {number} {location(elm)}: explicit shading"
        for elm in xp(table, "./w:tr/w:tc/w:tcPr/w:tcBorders/*"):
            tag = E.QName(elm).localname
            row = next(elm.iterancestors(w("tr")))
            allowed = tag == "bottom" and row is header and row is not rows[-1]
            if not allowed and elm.get(w("val")) not in ("nil", "none"):
                yield f"table {number} {location(elm)}: extra cell border"


def protected_displays(root):
    return [E.tostring(table, method="c14n") for table in xp(root, ".//w:tbl")
            if table_kind(table) == "equation_container"]


def checks(root, args):
    return [*table_issues(root, args.note_pattern, args.font), *border_issues(root)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("docx", type=Path)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--dry-run", action="store_true")
    modes.add_argument("--apply", action="store_true")
    destinations = parser.add_mutually_exclusive_group()
    destinations.add_argument("--output", type=Path, help="new staging DOCX")
    destinations.add_argument("--in-place", action="store_true", help="replace the authorized input after backup")
    parser.add_argument("--backup", type=Path, help="new backup path; defaults to output with .backup.docx suffix")
    parser.add_argument("--font", default="Times New Roman")
    parser.add_argument("--note-pattern", default=NOTE, type=regex_arg)
    parser.add_argument("--json", nargs="?", const="-")
    args = parser.parse_args()
    if args.apply and not (args.output or args.in_place):
        parser.error("--apply needs --output or --in-place")
    if args.dry_run and (args.output or args.in_place or args.backup):
        parser.error("--dry-run takes no output DOCX or backup")
    try:
        parts = read_package(args.docx)
        roots = {n: xml(blob) for n, blob in parts.items() if STORIES.fullmatch(n)}
        findings, changes = [], {}
        inventory = [item for part, root in roots.items() for item in table_inventory(root, part)]
        if args.apply:
            protected = {part: protected_displays(root) for part, root in roots.items()}
            for item in inventory:
                if item["kind"] == "ambiguous":
                    raise ValueError(f"Ambiguous OLE layout at {item['part']} {item['location']}")
        for part, root in roots.items():
            original = signature(root)
            regions = list(table_regions(root, args.note_pattern))
            if args.dry_run:
                findings.extend(f"{part}: {issue}" for issue in checks(root, args))
            elif regions:
                for label, region, size in regions:
                    convert_math(region, label)
                    for run in xp(region, ".//w:r[w:t[normalize-space()]]"):
                        table = next(run.iterancestors(q("w", "tbl")), None)
                        if size == 17 or table is region:
                            format_run(run, args.font, size)
                    if size == 19:
                        format_table(region)
                changes[part] = serialize(root, original)
        if args.apply:
            output = args.docx if args.in_place else args.output
            backup = args.backup or output.with_suffix(".backup.docx")
            if backup.resolve() == output.resolve():
                raise ValueError("Backup and output must differ")
            if not output.parent.is_dir() or (output.exists() and not args.in_place):
                raise ValueError("Staging output needs an existing parent and a new filename")

            def validate(package):
                for part in changes:
                    final = xml(package[part])
                    if protected_displays(final) != protected[part]:
                        raise ValueError(f"{part}: protected equation container changed")
                    faults = checks(final, args)
                    if faults:
                        raise ValueError(f"{part}: {faults[0]}")

            with args.docx.open("rb") as source, backup.open("xb") as copy:
                shutil.copyfileobj(source, copy)
            if read_package(backup) != parts:
                raise ValueError("Backup differs from the input snapshot")
            atomic_package(args.docx, parts, changes, output, validate)
        data = {"status": "fail" if findings else "pass", "tables": sum(len(xp(root, ".//w:tbl")) for root in roots.values()),
                "table_inventory": inventory,
                "table_counts": {k: sum(x["kind"] == k for x in inventory) for k in ("data", "equation_container", "ambiguous")},
                "findings": findings, "modified_parts": list(changes)}
        report(data, args.json)
        return int(bool(findings))
    except UnsupportedMath as error:
        print(f"{parser.prog}: {error}", file=sys.stderr)
        return 1
    except Exception as error:
        print(f"{parser.prog}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

