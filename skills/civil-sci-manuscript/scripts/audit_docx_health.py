"""Audit DOCX structure, typography, live fields and physical figure dimensions.

Exit 0 for passed checks, 1 for gate findings, and 2 for input/runtime errors.
The table and package utilities are also used by the two DOCX writers.
"""

import argparse
from collections import Counter
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import posixpath
import re
import sys
import tempfile
from urllib.parse import unquote
from zipfile import ZIP_DEFLATED, ZipFile

from lxml import etree as E

NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "o": "urn:schemas-microsoft-com:office:office",
    "v": "urn:schemas-microsoft-com:vml",
}
DOC = "word/document.xml"
STORY = re.compile(r"word/(?:document|header\d+|footer\d+|footnotes|endnotes|comments)\.xml")
PIC = "{http://schemas.openxmlformats.org/drawingml/2006/picture}"
SVG = "{http://www.w3.org/2000/svg}"
EXEMPT_CATEGORIES = {"photo", "spatial_field", "schematic", "colorbar", "scale_bar", "table_graphic"}
GEOMETRY_TOL_MM = 0.01
NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
GEOMETRY_CSS = re.compile(
    r"(?:^|[;{])\s*(?:[\w-]*transform[\w-]*|x|y|width|height|d|clip(?:-path|-rule)?|mask(?:-[\w-]+)?|"
    r"filter|display|visibility|offset[\w-]*|all)\s*:|@import\b", re.I)
PICTURES = (".//wp:inline[.//a:blip and not(ancestor::mc:Fallback)] | "
            ".//wp:anchor[.//a:blip and not(ancestor::mc:Fallback)] | "
            ".//v:shape[v:imagedata and not(ancestor::w:object) and not(ancestor::mc:Fallback)]")
NOTE = r"^\s*(?:Table\s+notes?|Notes?)\s*[:.]"
REFERENCES = r"^\s*(?:\d+(?:\.\d+)*\.?\s+)?(?:References|Bibliography|Works Cited)\s*$"
AFTER_REFERENCES = r"^\s*(?:Appendix(?:\s|$)|Supplementary (?:Material|Information)\b|Supporting Information\b)"
ABSTRACT = r"^\s*Abstract\b\s*(?:[:.—–-]\s*|\s*$)"
ABSTRACT_END = r"^\s*(?:Key\s*words|Index terms|Introduction)\b|^\s*\d+(?:\.\d+)*[.)]?\s+\S"
BROKEN = re.compile(r"Error!\s*(?:Reference source not found|Bookmark not defined|No text of specified style|Not a valid bookmark)|(?:错误|錯誤)[!！]\s*(?:未找到引用源|未定義書籤|未定义书签)", re.I)
DEFAULT_TERMS = {
    "benchmark": r"\bbenchmarks?\b",
    "leg": r"\blegs?\b",
    "bare-steel": r"\bbare[- ]steel\b",
    "internal shorthand": r"\b(?:ablation|parameter card|guard condition|solver arm)\b",
    "unsupported certainty": r"\b(?:confirmed consistent accuracy|without altering any constitutive parameters)\b",
}


def q(prefix, tag):
    return "{%s}%s" % (NS[prefix], tag)


def xp(node, path):
    return node.xpath(path, namespaces=NS)


def visible(node):
    return "".join(xp(node, ".//w:t[not(ancestor::w:del)]/text()"))


def location(node):
    return node.getroottree().getpath(node)


def xml(data):
    return E.fromstring(data, E.XMLParser(resolve_entities=False, no_network=True))


def signature(root):
    return dict(root.nsmap), root.get(q("mc", "Ignorable"))


def namespace_errors(root):
    issues = []
    for elm in root.iter():
        for name, tag in ((q("mc", "Ignorable"), None), ("Requires", q("mc", "Choice"))):
            if name in elm.attrib and (tag is None or elm.tag == tag):
                for prefix in elm.get(name).split():
                    if prefix not in elm.nsmap:
                        issues.append(f"{location(elm)}: unbound prefix {prefix!r} in {name}")
    return issues


def read_package(path):
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(set(names)) != len(names) or DOC not in names:
            raise ValueError("Duplicate ZIP member or missing Word document part")
        return {name: archive.read(name) for name in names}


def serialize(root, before):
    if signature(root) != before or namespace_errors(root):
        raise ValueError("Root namespaces or markup-compatibility bindings changed")
    blob = E.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True)
    checked = xml(blob)
    if signature(checked) != before or namespace_errors(checked):
        raise ValueError("Namespace bindings changed on XML round trip")
    return blob


def atomic_package(source, original, changes, output, validate):
    """Stage on the destination volume. Recheck source and destination before replacing."""
    if output.is_symlink():
        raise ValueError("Output must not be a symlink")
    output = output.resolve()
    source = source.resolve()
    if not output.parent.is_dir():
        raise ValueError("Output must have an existing parent")
    same = output == source
    if output.exists() and not same:
        raise FileExistsError(f"Output already exists: {output}")
    candidate = original | changes
    with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".docx", delete=False) as tmp:
        stage = Path(tmp.name)
    try:
        with ZipFile(stage, "w", ZIP_DEFLATED) as archive:
            for name, blob in candidate.items():
                archive.writestr(name, blob)
        reread = read_package(stage)
        if reread != candidate:
            raise ValueError("Staged DOCX package differs from the intended parts")
        validate(reread)
        if read_package(source) != original or (not same and output.exists()):
            raise ValueError("Input or output changed during staging")
        os.replace(stage, output)
    finally:
        stage.unlink(missing_ok=True)


def get_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def regex_arg(value):
    try:
        return re.compile(value, re.I)
    except re.error as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def report(result, target):
    data = json.dumps(result, ensure_ascii=False, indent=2)
    if target is None or target == "-":
        print(data)
    else:
        with Path(target).open("x", encoding="utf-8") as destination:
            destination.write(data + "\n")


def relationships(parts, part):
    folder, name = posixpath.split(part)
    relpart = posixpath.join(folder, "_rels", name + ".rels")
    result = {}
    if relpart in parts:
        for rel in xml(parts[relpart]):
            target = unquote(rel.get("Target", ""))
            external = rel.get("TargetMode") == "External"
            if not external:
                target = (target.lstrip("/") if target.startswith("/") else
                          posixpath.normpath(posixpath.join(folder, target)))
            result[rel.get("Id")] = (target, external)
    return result


def table_kind(table):
    """Reserve only unmistakable numbered displays. Uncertain OLE layouts are audit-only."""
    rows = xp(table, "./w:tr")
    objects = xp(table, ".//o:OLEObject")
    labels = xp(table, './/w:bookmarkStart[starts-with(@w:name,"ZEqnNum")]')
    # Allow data tables with a marked text header and real body values, even
    # when some cells embed equations. Never exempt every table containing OLE.
    if not labels:
        if not objects:
            return "data"
        if (len(rows) > 1 and xp(rows[0], './w:trPr/w:tblHeader[not(@w:val="0" or @w:val="false" or @w:val="off")]')
                and visible(rows[0]).strip() and (len(rows) > 2 or not xp(rows[0], ".//w:object"))
                and any(visible(row).strip() for row in rows[1:])):
            return "data"
    cells = [xp(row, "./w:tc") for row in rows]
    possible = len(rows) in (1, 2) and all(len(row) == 3 for row in cells)
    if not possible or len(objects) != len(rows) or len(labels) > 1:
        return "ambiguous"
    if xp(table, ".//w:tbl | .//m:oMath | .//w:drawing | .//w:pict | .//w:gridSpan | .//w:hMerge | .//w:trPr/w:tblHeader"):
        return "ambiguous"
    edges = xp(table, ".//w:tblBorders/* | .//w:tcBorders/* | .//w:pBdr/*")
    if any(el.get(q("w", "val")) not in ("nil", "none") for el in edges):
        return "ambiguous"
    if xp(table, "./w:tblPr/w:tblStyle") and len(xp(table, "./w:tblPr/w:tblBorders/*")) < 6:
        return "ambiguous"
    if xp(table, ".//w:sym | .//w:altChunk | .//w:del | .//w:ins | .//w:subDoc"):
        return "ambiguous"
    if len(xp(table, ".//w:object")) != len(rows) or xp(table, ".//w:fldSimple | .//w:sdt"):
        return "ambiguous"
    for i, (pad, equation, number) in enumerate(cells):
        if (visible(pad).strip() or visible(equation).strip() or xp(pad, ".//w:object") or
                xp(equation, ".//w:instrText") or
                len(xp(equation, './/w:object/o:OLEObject[@ProgID="Equation.DSMT4"]')) != 1):
            return "ambiguous"
        if xp(pad, ".//w:instrText") or xp(pad, "./w:tcPr/w:vMerge") or xp(equation, "./w:tcPr/w:vMerge"):
            return "ambiguous"
        if len(rows) == 1 and xp(number, "./w:tcPr/w:vMerge"):
            return "ambiguous"
        if len(rows) == 2:
            merge = xp(number, "./w:tcPr/w:vMerge")
            if len(merge) != 1 or merge[0].get(q("w", "val"), "continue") != ("restart" if not i else "continue"):
                return "ambiguous"
        if i and visible(number).strip():
            return "ambiguous"
    target = cells[0][2]
    value = visible(target).strip()
    if labels:
        if (target not in labels[0].iterancestors() or not value or
                value.startswith("(") != value.endswith(")")):
            return "ambiguous"
        if not re.fullmatch(r"\(?[A-Za-z]?(?:\.\s*)?\d+(?:\.\d+)*[a-z]?\)?", value):
            return "ambiguous"
    elif not re.fullmatch(r"\((?:S\.)?\d+\)", value):
        return "ambiguous"
    return "equation_container"


def table_inventory(root, part):
    for index, table in enumerate(xp(root, ".//w:tbl"), 1):
        yield dict(part=part, table=index, kind=table_kind(table), location=location(table))


LONG_DECIMAL = re.compile(r"(?<![\w.])[+−-]?(?:\d+)?\.\d{7,}(?![\w]|\.\d|\s*(?:[eE][+\-−]?\d|[×·x]\s*10))")
NON_VALUES = re.compile(r"(?:https?://|www\.|(?:doi\s*:\s*)?10\.\d{4,9}/)\S+|\[[\d.,\s–-]+\]", re.I)


def candidates(root, part, pattern):
    def decimals(node, role, **where):
        text = NON_VALUES.sub(" ", visible(node))
        for hit in LONG_DECIMAL.finditer(text):
            yield dict(rule="long_decimal", part=part, role=role, location=location(node),
                       value=hit.group(), **where)

    for label, region, _ in table_regions(root, pattern):
        if region.tag == q("w", "p"):
            yield from decimals(region, "note", table_label=label)
            continue
        by_column = {}
        rows = xp(region, "./w:tr")
        marked = xp(region, './w:tr/w:trPr/w:tblHeader[not(@w:val="0" or @w:val="false" or @w:val="off")]')
        for i, row in enumerate(rows, 1):
            header = bool(xp(row, './w:trPr/w:tblHeader[not(@w:val="0" or @w:val="false" or @w:val="off")]')) or (not marked and i == 1)
            column = 1 + int(next(iter(xp(row, "./w:trPr/w:gridBefore/@w:val")), "0"))
            for cell in xp(row, "./w:tc"):
                span = int(next(iter(xp(cell, "./w:tcPr/w:gridSpan/@w:val")), "1"))
                for para in xp(cell, "./w:p"):
                    yield from decimals(para, "table", table_label=label, row=i, column=column)
                    if header or span != 1 or xp(cell, "./w:tcPr/w:hMerge | ./w:tcPr/w:vMerge") or not visible(para).strip():
                        continue
                    for jc in xp(para, "./w:pPr/w:jc/@w:val"):
                        by_column.setdefault(column, {}).setdefault(jc, []).append(i)
                column += span
        for col, values in by_column.items():
            if len(values) > 1:
                yield dict(rule="mixed_alignment", part=part, table_label=label,
                           location=location(region), column=col, rows_by_alignment=values)
    for para in xp(root, ".//w:p[not(ancestor::w:tbl)]"):
        if re.match(r"^\s*Fig(?:ure)?\.?\s+[A-Z]?\d+(?:[.-]\d+)*\s*[.:–—]", visible(para), re.I):
            yield from decimals(para, "figure_caption")


def table_regions(root, note_pattern):
    for number, table in enumerate(xp(root, ".//w:tbl"), 1):
        if table_kind(table) == "equation_container":
            continue
        yield f"table {number}", table, 19
        note = table.getnext()
        while note is not None and note.tag == q("w", "p") and note_pattern.search(visible(note)):
            yield f"table {number} note", note, 17
            note = note.getnext()


def table_issues(root, note_pattern, font):
    for label, region, size in table_regions(root, note_pattern):
        for math_node in xp(region, ".//m:oMathPara | .//m:oMath[not(ancestor::m:oMathPara)]"):
            yield f"{label} {location(math_node)}: OMML"
        for run in xp(region, ".//w:r[w:t[normalize-space()] and not(ancestor::m:oMath)]"):
            fonts = xp(run, "./w:rPr/w:rFonts")
            expected = {"ascii", "hAnsi", "eastAsia", "cs"}
            actual = {E.QName(a).localname for a in fonts[0].attrib} if fonts else set()
            sizes = [xp(run, f"./w:rPr/w:{tag}/@w:val") for tag in ("sz", "szCs")]
            if (not fonts or not expected <= actual or any(a.lower().endswith("theme") for a in actual)
                    or any(fonts[0].get(q("w", name)) != font for name in expected)
                    or sizes != [[str(size)], [str(size)]]):
                yield f"{label} {location(run)}: expected {font} {size / 2:g} pt: {visible(run)[:70]!r}"


@dataclass
class Field:
    start: E._Element
    instructions: list = field(default_factory=list)
    cache: list = field(default_factory=list)
    separate: E._Element | None = None
    end: E._Element | None = None
    nested: bool = False
    simple: bool = False

    @property
    def code(self):
        if self.simple:
            return self.start.get(q("w", "instr"), "").strip()
        return "".join(node.text or "" for node in self.instructions).strip()

    @property
    def result(self):
        return "".join(node.text or "" for node in self.cache)


def scan_fields(root):
    """Read split instructions, nested fields and fields spanning paragraphs."""
    fields, stack, problems = [], [], []
    for node in root.iter():
        if any(parent.tag == q("w", "del") for parent in node.iterancestors()):
            continue
        tag = node.tag
        if tag == q("w", "fldSimple"):
            fields.append(Field(node, cache=xp(node, ".//w:t"), end=node, simple=True))
        elif tag == q("w", "fldChar"):
            kind = node.get(q("w", "fldCharType"))
            if kind == "begin":
                for active in stack:
                    active.nested = True
                stack.append(Field(node))
            elif kind in ("separate", "end"):
                if not stack:
                    problems.append(f"{location(node)}: orphan field {kind}")
                elif kind == "end":
                    stack[-1].end = node
                    fields.append(stack.pop())
                elif stack[-1].separate is None:
                    stack[-1].separate = node
                else:
                    problems.append(f"{location(node)}: repeated field separator")
        elif tag == q("w", "instrText") and stack and stack[-1].separate is None:
            stack[-1].instructions.append(node)
        elif tag == q("w", "t"):
            for active in stack:
                if active.separate is not None:
                    active.cache.append(node)
    for active in stack:
        problems.append(f"{location(active.start)}: unclosed field")
    return fields, problems


def reference_section(root, bibliography, references_pattern, after_references):
    body = root.find(q("w", "body"))
    blocks = list(body)
    start = next((i for i, block in enumerate(blocks) if block.tag == q("w", "p")
                  and references_pattern.search(visible(block))), len(blocks))
    bounds = []
    for item in bibliography:
        first, last = (next((block for block in node.iterancestors() if block.getparent() is body), None)
                       for node in (item.start, item.end))
        if first is not None and last is not None:
            bounds.append((blocks.index(first), blocks.index(last)))
    if bounds:
        return min(start, min(first for first, _ in bounds)), max(last for _, last in bounds) + 1
    end = next((i for i in range(start + 1, len(blocks)) if blocks[i].tag == q("w", "p")
                and after_references.search(visible(blocks[i]))), len(blocks))
    return start, end


def bibliography_count(bibs, blocks, start, end):
    if not bibs:
        return sum(bool(visible(p).strip()) for p in blocks[start + 1:end] if p.tag == q("w", "p"))
    return sum(len({next(t.iterancestors(q("w", "p")), t) for t in b.cache
                    if (t.text or "").strip()}) for b in bibs)


WORD = re.compile(r"[^\W_]+(?:[’'-][^\W_]+)*", re.UNICODE)


def abstract_words(blocks, args):
    contents = []
    started = False
    for paragraph in blocks:
        if paragraph.tag != q("w", "p"):
            if started:
                break
            continue
        line = visible(paragraph).strip()
        if not started:
            found = args.abstract_pattern.search(line)
            if found:
                started = True
                contents.append(line[found.end():])
            continue
        style = xp(paragraph, "./w:pPr/w:pStyle/@w:val")
        if args.abstract_end.search(line) or any(s.lower().startswith("heading") for s in style):
            break
        contents.append(line)
    return len(WORD.findall(" ".join(contents))) if started else None


def length_mm(value):
    match = re.fullmatch(r"\s*(\d+(?:\.\d*)?|\.\d+)\s*(mm|cm|in|pt|pc|px)?\s*", str(value))
    if not match:
        raise ValueError(f"Unsupported absolute SVG length {value!r}")
    factors = {"mm": 1, "cm": 10, "in": 25.4, "pt": 25.4 / 72, "pc": 25.4 / 6, "px": 25.4 / 96}
    return float(match[1]) * factors[match[2] or "px"]


def svg_typography(root, explicit_width, declared_min):
    source_width = explicit_width or length_mm(root.get("width"))
    if declared_min is not None:
        return source_width, float(declared_min)
    source_height = length_mm(root.get("height")) if root.get("height") else None
    view_box = root.get("viewBox")
    if view_box:
        _, _, view_width, view_height = map(float, re.split(r"[\s,]+", view_box.strip()))
        scale = source_width / view_width
        if source_height and not math.isclose(scale, source_height / view_height, rel_tol=1e-3):
            raise ValueError("Nonuniform SVG viewport requires reviewed source_min_pt")
    else:
        scale = 25.4 / 96
    styles = root.xpath(".//*[local-name()='style']/text()")
    if (root.xpath(".//*[local-name()='use']") or
            any(re.search(r"(?:font[\w-]*|transform|all)\s*:|@(?:import|font-face)", style, re.I) for style in styles)):
        raise ValueError("SVG CSS classes or symbol references require reviewed source_min_pt")
    sizes = []
    for node in root.xpath(".//*[local-name()='text' or local-name()='tspan']"):
        if not (node.text or "").strip() and not any((child.tail or "").strip() for child in node):
            continue
        font = None
        affine = (1.0, 0.0, 0.0, 1.0)
        for parent in [node, *node.iterancestors()]:
            styles = dict(pair.split(":", 1) for pair in parent.get("style", "").split(";") if ":" in pair)
            styles = {key.strip(): value.strip() for key, value in styles.items()}
            if font is None:
                font = styles.get("font-size", parent.get("font-size"))
                if font is None and "font" in styles:
                    match = re.search(r"(\d+(?:\.\d+)?(?:px|pt|mm|cm|in|pc))\s", styles["font"])
                    if not match:
                        raise ValueError("Unsupported SVG font shorthand")
                    font = match[1]
            subset = (1.0, 0.0, 0.0, 1.0)
            raw = parent.get("transform", "")
            transforms = re.findall(r"([A-Za-z]+)\s*\(([^)]*)\)", raw)
            if re.sub(r"[A-Za-z]+\s*\([^)]*\)|[\s,]", "", raw):
                raise ValueError(f"Unsupported SVG transform {raw!r}")
            for kind, values in transforms:
                v = [float(i) for i in re.split(r"[\s,]+", values.strip())]
                if kind == "matrix" and len(v) == 6:
                    transform = tuple(v[:4])
                elif kind == "scale" and len(v) in (1, 2):
                    transform = (v[0], 0.0, 0.0, v[-1])
                elif kind == "rotate" and len(v) in (1, 3):
                    sine, cosine = math.sin(math.radians(v[0])), math.cos(math.radians(v[0]))
                    transform = (cosine, sine, -sine, cosine)
                elif kind == "translate" and len(v) in (1, 2):
                    continue
                else:
                    raise ValueError(f"Unsupported SVG transform {kind}")
                subset = product(subset, transform)
            affine = product(subset, affine)
        if font is None:
            raise ValueError("SVG label lacks an explicit or inherited font size")
        font_user_units = length_mm(font) * 96 / 25.4
        sizes.append(font_user_units * scale * 72 / 25.4 * math.hypot(*affine[2:]))
    if not sizes:
        raise ValueError("SVG has no measurable live text; provide reviewed source_min_pt")
    return source_width, min(sizes)


def product(left, right):
    a, b, c, d = left
    e, f, g, h = right
    return a*e + c*f, b*e + d*f, a*g + c*h, b*g + d*h


def svg_numbers(raw):
    if not re.fullmatch(rf"\s*{NUMBER}(?:(?:\s*,\s*|\s+|(?=[+-])){NUMBER})*\s*", raw):
        raise ValueError(f"invalid SVG numeric list {raw!r}")
    values = [float(value) for value in re.findall(NUMBER, raw)]
    if not all(map(math.isfinite, values)):
        raise ValueError("nonfinite SVG coordinate")
    return values


def compose(outer, inner):
    sx, sy, tx, ty = outer
    a, b, x, y = inner
    return sx * a, sy * b, sx * x + tx, sy * y + ty


def svg_transform(node):
    raw = node.get("transform", "")
    calls = list(re.finditer(r"([A-Za-z]+)\s*\(([^()]*)\)", raw))
    if re.sub(r"[A-Za-z]+\s*\([^()]*\)|[\s,]", "", raw):
        raise ValueError(f"invalid SVG transform {raw!r}")
    mapping = (1., 1., 0., 0.)
    for call in calls:
        kind, values = call.groups()
        v = svg_numbers(values)
        if kind == "translate" and len(v) in (1, 2):
            step = (1., 1., v[0], v[1] if len(v) == 2 else 0.)
        elif kind == "scale" and len(v) in (1, 2):
            step = (v[0], v[-1], 0., 0.)
        elif kind == "matrix" and len(v) == 6 and v[1] == v[2] == 0:
            step = (v[0], v[3], v[4], v[5])
        else:
            raise ValueError(f"unsupported SVG transform {call[0]!r}")
        mapping = compose(mapping, step)
    if not all(map(math.isfinite, mapping)) or not all(mapping[:2]):
        raise ValueError("singular or nonfinite SVG transform")
    return mapping


def svg_viewport(root, w, h):
    if "viewBox" not in root.attrib:
        return (25.4 / 96, 25.4 / 96, 0., 0.)
    x, y, vw, vh = svg_numbers(root.get("viewBox"))
    if min(vw, vh) <= 0:
        raise ValueError("SVG viewBox dimensions must be positive")
    sx, sy = w / vw, h / vh
    alignment = root.get("preserveAspectRatio", "xMidYMid meet").split()
    if alignment in (["none"], ["none", "meet"]):
        return (sx, sy, -x * sx, -y * sy)
    if len(alignment) not in (1, 2) or (len(alignment) == 2 and alignment[1] != "meet"):
        raise ValueError("unsupported or cropped SVG viewport")
    match = re.fullmatch(r"x(Min|Mid|Max)Y(Min|Mid|Max)", alignment[0])
    if not match:
        raise ValueError("unsupported SVG preserveAspectRatio")
    s = min(sx, sy)
    offsets = {"Min": 0., "Mid": 0.5, "Max": 1.}
    return (s, s, (w - vw * s) * offsets[match[1]] - x * s,
            (h - vh * s) * offsets[match[2]] - y * s)


def local_rect(node):
    if any(svg_numbers(node.get(a, "0")) != [0.] for a in ("rx", "ry")):
        raise ValueError("rounded SVG rectangle cannot establish a box")
    x, y, w, h = (float_value(node.get(a, "0")) for a in ("x", "y", "width", "height"))
    if min(w, h) <= 0:
        raise ValueError("SVG rectangle dimensions must be positive")
    return x, y, w, h


def float_value(raw):
    value, = svg_numbers(raw)
    return value


def background_rect(node):
    if node.tag == SVG + "rect":
        return local_rect(node)
    raw = node.get("d", "")
    tokens = re.findall(rf"{NUMBER}|[A-Za-z]", raw)
    if re.sub(rf"{NUMBER}|[A-Za-z]|[\s,]", "", raw):
        raise ValueError("invalid SVG axis background path")
    points = [(0., 0.)]
    command = None
    while tokens:
        if tokens[0].isalpha():
            command = tokens.pop(0)
        if command in ("Z", "z") and not tokens:
            break
        x, y = points[-1]
        if command in ("M", "m", "L", "l"):
            if (len(points) == 1) != (command in ("M", "m")):
                raise ValueError("SVG axis background must have a single subpath")
            dx, dy = (float_value(tokens.pop(0)) for _ in range(2))
            points.append((dx + x, dy + y) if command.islower() else (dx, dy))
            command = "l" if command.islower() else "L"
        elif command in ("H", "h", "V", "v") and len(points) > 1:
            value = float_value(tokens.pop(0))
            points.append({"H": (value, y), "h": (x + value, y),
                           "V": (x, value), "v": (x, y + value)}[command])
        else:
            raise ValueError("SVG axis background must be a rectangular path")
    points = points[1:]
    if len(points) == 5 and points[-1] == points[0]:
        points.pop()
    if len(points) != 4 or len(set(points)) != 4 or not all(
        (a[0] == b[0]) != (a[1] == b[1]) for a, b in zip(points, points[1:] + points[:1])
    ):
        raise ValueError("SVG axis background must have four rectangular corners")
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


def transform_box(box, mapping):
    x, y, w, h = box
    sx, sy, tx, ty = mapping
    result = (sx * (x if sx > 0 else x + w) + tx, sy * (y if sy > 0 else y + h) + ty,
              abs(sx) * w, abs(sy) * h)
    if not all(map(math.isfinite, result)) or min(result[2:]) <= 0:
        raise ValueError("transformed box dimensions must be finite and positive")
    return result


def box_ratio(box):
    ratio = box[3] / box[2]
    if not math.isfinite(ratio) or ratio <= 0:
        raise ValueError("box aspect ratio must be finite and positive")
    return ratio


def close_geometry(a, b):
    return all(abs(x - y) <= GEOMETRY_TOL_MM for x, y in zip(a, b))


def svg_mapping(node, root, viewport):
    chain = [*reversed(list(node.iterancestors())), node]
    if not chain or chain[0] is not root or any(n.tag == SVG + "svg" for n in chain[1:]):
        raise ValueError("nested SVG viewport requires explicit reconstruction")
    mapping = viewport
    for parent in chain:
        if (parent.tag in {SVG + name for name in ("defs", "symbol", "switch", "foreignObject")}
                or parent.get("mask", "none") != "none" or parent.get("filter", "none") != "none"
                or parent.get("display") == "none" or parent.get("visibility") in ("hidden", "collapse")
                or any(parent.get(a) is not None for a in ("transform-origin", "transform-box", "clip"))):
            raise ValueError("SVG geometry has an unsupported container, effect or transform origin")
        # The outermost SVG transform acts on the viewport, not in viewBox units.
        if parent is root and parent.get("transform"):
            raise ValueError("unsupported transform on the root SVG viewport")
        mapping = compose(mapping, svg_transform(parent))
    return mapping


def svg_axis_box(group, root, ids, viewport, canvas):
    marked = [n for n in group if n.get("data-axes-background") is not None]
    children = [n for n in group if isinstance(n.tag, str)]
    if len(marked) > 1 or not children:
        raise ValueError("missing or ambiguous SVG axis background")
    background = marked[0] if marked else children[0]
    if background.tag == SVG + "g" and re.fullmatch(r"patch_\d+", background.get("id", "")):
        patches = [n for n in background if isinstance(n.tag, str)]
        if len(patches) != 1:
            raise ValueError("SVG axis background patch must contain one rectangle or path")
        background = patches[0]
    if background.tag not in (SVG + "rect", SVG + "path"):
        raise ValueError("missing SVG axis background rect or path")
    if any(n.get("clip-path", "none") != "none" for n in group.iterancestors()):
        raise ValueError("ancestor clip prevents reconstruction of the SVG axis box")
    box = transform_box(background_rect(background), svg_mapping(background, root, viewport))
    clips = {}
    for owner in group.iter(SVG + "*"):
        clip = owner.get("clip-path", "none")
        if clip == "none":
            continue
        match = re.fullmatch(r"url\(\s*#([^\s)]+)\s*\)", clip)
        if not match or match[1] not in ids:
            raise ValueError("missing or unsupported SVG clip-path reference")
        path = ids[match[1]]
        if path.tag != SVG + "clipPath" or path.get("clipPathUnits", "userSpaceOnUse") != "userSpaceOnUse":
            raise ValueError("SVG clipPath must use userSpaceOnUse coordinates")
        rectangles = [n for n in path if isinstance(n.tag, str)]
        if len(rectangles) != 1:
            raise ValueError("SVG clipPath must contain one rectangle")
        rect = rectangles[0]
        if rect.tag != SVG + "rect" or any(
            n.get(a, "none") != "none" for n in (path, rect) for a in ("clip-path", "mask", "filter")
        ):
            raise ValueError("SVG clipPath must contain one unclipped rectangle")
        mapping = svg_mapping(owner, root, viewport)
        mapping = compose(compose(mapping, svg_transform(path)), svg_transform(rect))
        clips[(match[1], mapping)] = transform_box(local_rect(rect), mapping)
    if not clips or any(not close_geometry(box, clip) for clip in clips.values()):
        raise ValueError("SVG clipPath rectangle is missing or disagrees with the axis background")
    x, y, w, h = box
    if min(x, y) < -GEOMETRY_TOL_MM or x + w > canvas[0] + GEOMETRY_TOL_MM or y + h > canvas[1] + GEOMETRY_TOL_MM:
        raise ValueError("SVG axis box is cropped by the source canvas")
    return box


def manifest_numbers(entry, key, size, positive_from):
    values = entry.get(key)
    if (not isinstance(values, list) or len(values) != size
            or any(type(v) not in (float, int) or not math.isfinite(v) for v in values)
            or min(values[positive_from:]) <= 0):
        raise ValueError(f"{key} must contain {size} finite numbers and positive dimensions")
    return values


def figure_entries(manifest, stories, findings):
    entries = {}
    labels = set()
    figures = manifest.get("figures") if isinstance(manifest, dict) else None
    if not isinstance(figures, list):
        findings.append("figure manifest must provide a figures array")
        return entries
    for entry in figures:
        label = entry.get("figure_id") if isinstance(entry, dict) else None
        index = entry.get("word_image_index") if isinstance(entry, dict) else None
        story = entry.get("word_part", DOC) if isinstance(entry, dict) else None
        if not isinstance(label, str) or not label.strip() or type(index) is not int or index < 1:
            findings.append(f"figure_id {label!r}: expected a figure ID and positive word_image_index")
        elif not isinstance(story, str) or story not in stories:
            findings.append(f"figure_id {label!r}: word_part has no Word story")
        elif index in entries.get(story, {}) or label in labels:
            findings.append(f"figure_id {label!r}: duplicate figure ID or placement index")
        else:
            entries.setdefault(story, {})[index] = entry
            labels.add(label)
    return entries


def figure_sources(entry, directory):
    hashes = entry.get("sha256")
    if not isinstance(hashes, dict):
        raise ValueError("sha256 must provide png and svg file digests")
    blobs = {}
    for kind in ("png", "svg"):
        name = entry.get(f"source_{kind}")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"source_{kind} must identify a file")
        expected = hashes.get(kind)
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
            raise ValueError(f"sha256.{kind} must be a SHA-256 digest")
        blobs[kind] = (directory / name).read_bytes()
        if hashlib.sha256(blobs[kind]).hexdigest() != expected.lower():
            raise ValueError(f"source_{kind} SHA-256 differs from the figure manifest")
    root = xml(blobs["svg"])
    if root.tag != SVG + "svg" or any(isinstance(node, E._Entity) for node in root.iter()):
        raise ValueError("source_svg must contain an SVG root and no unresolved entities")
    canvas = tuple(length_mm(root.get(dim)) for dim in ("width", "height"))
    if not close_geometry(canvas, manifest_numbers(entry, "canvas_mm", 2, 0)) or min(canvas) <= 0:
        raise ValueError(f"SVG canvas {canvas} mm differs from canvas_mm or is nonpositive")
    png = blobs["png"]
    if png[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" or len(png) < 33:
        raise ValueError("source_png lacks a PNG IHDR")
    px, py = (int.from_bytes(png[i:i + 4], "big") for i in (16, 20))
    if (min(px, py) <= 0
            or abs(py * canvas[0] - px * canvas[1]) > (canvas[0] + canvas[1]) / 2 + 1e-6):
        raise ValueError("source_png and SVG canvas have different proportions beyond pixel rounding")
    for style in root.xpath(".//svg:style/text() | .//@style", namespaces={"svg": SVG[1:-1]}):
        if GEOMETRY_CSS.search(re.sub(r"/\*.*?\*/", "", style, flags=re.S)):
            raise ValueError("SVG CSS changes geometry, clipping or visibility")
    if root.getroottree().xpath("/processing-instruction('xml-stylesheet')"):
        raise ValueError("SVG external stylesheets prevent geometry verification")
    if root.xpath(".//*[@data-figure-axes and not(normalize-space(@id))]"):
        raise ValueError("SVG element marked data-figure-axes lacks an ID")
    ids = {}
    for node in root.xpath(".//*[@id]"):
        name = node.get("id")
        if name in ids:
            raise ValueError(f"duplicate SVG ID {name!r}")
        ids[name] = node
    return root, ids, canvas, svg_viewport(root, *canvas)


def word_picture(node, rels, parts, hashes):
    pictures = node.findall(f"./{q('a', 'graphic')}/{q('a', 'graphicData')}/{PIC}pic")
    if len(pictures) != 1 or len(xp(node, ".//a:blip")) != 1:
        raise ValueError("expected one ungrouped DrawingML picture with a wp:extent")
    picture = pictures[0]
    blips = picture.findall(f"./{PIC}blipFill/{q('a', 'blip')}")
    if len(blips) != 1:
        raise ValueError("expected one DrawingML picture fill")
    blip = blips[0]
    extensions = blip.xpath("./a:extLst/a:ext/*", namespaces=NS)
    vector = [e for e in extensions if E.QName(e).localname == "svgBlip"]
    if len(vector) > 1:
        raise ValueError("ambiguous embedded SVG alternate")
    for image in [blip, *vector]:
        reference = image.get(q("r", "embed"))
        target, external = rels.get(reference, ("", True))
        if image.get(q("r", "link")) is not None or external or not target.startswith("word/media/") or target not in parts:
            raise ValueError("embedded figure requires an internal word/media relationship")
        kind = Path(target).suffix.lower().lstrip(".")
        if (kind not in ("png", "svg") or (image in vector and kind != "svg")
                or hashlib.sha256(parts[target]).hexdigest() != hashes[kind].lower()):
            raise ValueError(f"embedded {kind or 'image'} SHA-256 or format differs from the figure manifest")
    if any(xp(node, path) for path in (".//a:tile", ".//a:custGeom", ".//a:scene3d", ".//a:sp3d")):
        raise ValueError("unsupported tiled, shaped or 3D Word picture")
    if any(g.get("prst") != "rect" for g in xp(node, ".//a:prstGeom")):
        raise ValueError("Word picture geometry is not rectangular")
    for rect in xp(node, ".//a:srcRect | .//a:fillRect"):
        if any(int(value) != 0 for value in rect.attrib.values()):
            raise ValueError(f"nonzero Word {E.QName(rect).localname} cannot be verified")
    extents = xp(node, "./wp:extent")
    if len(extents) != 1:
        raise ValueError("picture must provide one wp:extent")
    extent = extents[0]
    size = tuple(int(extent.get(dim)) for dim in ("cx", "cy"))
    if min(size) <= 0:
        raise ValueError("nonpositive Word wp:extent")
    transforms = xp(node, ".//a:xfrm")
    if len(transforms) > 1:
        raise ValueError("nested Word picture transforms cannot be verified")
    flip_h = flip_v = False
    if transforms:
        transform = transforms[0]
        if int(transform.get("rot", "0")) % 21600000:
            raise ValueError("Word picture rotation cannot be verified")
        off, ext = transform.find(q("a", "off")), transform.find(q("a", "ext"))
        if (off is not None and any(int(off.get(a)) for a in ("x", "y"))) or (
            ext is not None and tuple(int(ext.get(a)) for a in ("cx", "cy")) != size
        ):
            raise ValueError("Word a:xfrm offset or extent disagrees with wp:extent geometry")
        flips = [transform.get(key, "0") for key in ("flipH", "flipV")]
        if any(v not in ("0", "1", "false", "true") for v in flips):
            raise ValueError("invalid Word picture flip")
        flip_h, flip_v = (v in ("1", "true") for v in flips)
    return (*(value / 36000 for value in size), flip_h, flip_v)


def box_row(figure, panel=None, category=None):
    return {"figure_id": figure, "panel_id": panel, "category": category, "src_box_mm": None,
            "R_src": None, "placed_box_mm": None, "R_placed": None, "reasons": []}


def audit_figure(node, rels, parts, entry, args):
    rows = []
    problems = []
    placement = None
    source = None
    # Keep source metrics available when Word placement fails.
    try:
        source = figure_sources(entry, args.figure_dir)
    except (OSError, ValueError, TypeError, OverflowError, E.XMLSyntaxError) as error:
        problems.append(f"source: {error}")
    if source is not None:
        try:
            placement = word_picture(node, rels, parts, entry["sha256"])
        except (ValueError, TypeError, OverflowError) as error:
            problems.append(f"placement: {error}")
    figure = entry["figure_id"]
    panels = entry.get("panels")
    if not isinstance(panels, list) or not panels:
        row = box_row(figure)
        row["reasons"] = problems + ["missing or empty panels array"]
        return [row]
    axis_ids = set()
    panel_ids = set()
    for panel in panels:
        panel = panel if isinstance(panel, dict) else {}
        label, category, axis = (panel.get(key) for key in ("panel_id", "category", "svg_axes_id"))
        row = box_row(figure, label, category)
        row["reasons"].extend(problems)
        rows.append(row)
        try:
            if not isinstance(label, str) or not label.strip() or label in panel_ids:
                raise ValueError("missing or duplicate panel_id")
            panel_ids.add(label)
            if axis is not None:
                if not isinstance(axis, str) or not axis.strip() or axis in axis_ids:
                    raise ValueError("invalid or duplicate svg_axes_id")
                axis_ids.add(axis)
                if source is not None and (axis not in source[1] or source[1][axis].tag != SVG + "g"):
                    raise ValueError(f"missing SVG axis group {axis!r}")
            if category != "quantitative":
                if not isinstance(category, str) or category not in EXEMPT_CATEGORIES:
                    raise ValueError("missing or unknown panel category")
                reason = panel.get("exemption_reason")
                if not isinstance(reason, str) or not reason.strip():
                    raise ValueError("exempt panel requires a nonempty exemption_reason")
                if source is not None and axis is not None:
                    root, ids, _, viewport = source
                    svg_mapping(ids[axis], root, viewport)
                row["exemption_reason"] = reason
                continue
            if axis is None:
                raise ValueError("quantitative panel requires svg_axes_id")
            declared = manifest_numbers(panel, "box_mm", 4, 2)
            if source is None:
                continue
            root, ids, canvas, viewport = source
            box = svg_axis_box(ids[axis], root, ids, viewport, canvas)
            row.update(src_box_mm=box, R_src=box_ratio(box))
            if placement is not None:
                w, h, flip_h, flip_v = placement
                sx = w / canvas[0] * (-1 if flip_h else 1)
                sy = h / canvas[1] * (-1 if flip_v else 1)
                placed = transform_box(box, (sx, sy, w if flip_h else 0., h if flip_v else 0.))
                row.update(placed_box_mm=placed, R_placed=box_ratio(placed))
            if not close_geometry(box, declared):
                row["reasons"].append("measured SVG box differs from box_mm")
            low, high = args.box_ratio_min, args.box_ratio_max
            for key in ("R_src", "R_placed"):
                ratio = row[key]
                if ratio is not None and not low - 1e-12 <= ratio <= high + 1e-12:
                    row["reasons"].append(f"{key} {ratio:.9f} outside [{low:g}, {high:g}]")
        except (ValueError, TypeError, IndexError, OverflowError) as error:
            row["reasons"].append(str(error))
    if source is not None:
        for axis, group in source[1].items():
            if (group.tag == SVG + "g" and (re.fullmatch(r"axes_\d+", axis)
                    or group.get("data-figure-axes") is not None) and axis not in axis_ids):
                row = box_row(figure, axis)
                row["reasons"].append("SVG axis group has no panel registration")
                rows.append(row)
    return rows


def audit_images(root, rels, parts, args, findings, figure_entries=None):
    images = []
    entries = [entry for entry in args.assets.get("figures", []) if entry.get("word_image_index") is not None]
    by_id = {entry["word_image_index"]: entry for entry in entries}
    if len(by_id) != len(entries) or any(type(index) is not int or index < 1 for index in by_id):
        raise ValueError("Asset image indices must be unique positive integers")
    nodes = xp(root, PICTURES)
    for number, node in enumerate(nodes, 1):
        targets = []
        for ref in xp(node, ".//a:blip/@r:embed | .//a:blip/@r:link | .//v:imagedata/@r:id"):
            target, external = rels.get(ref, (None, False))
            if target is None or (not external and target not in parts):
                findings.append(f"image {number}: unresolved relationship {ref}")
            targets.append((target, external))
        info = {"index": number, "location": location(node), "targets": targets,
                "effective_min_pt": None, "typography": "unverified"}
        images.append(info)
        if figure_entries is not None:
            if number in figure_entries:
                boxes = audit_figure(node, rels, parts, figure_entries[number], args)
            else:
                row = box_row(None)
                row["reasons"].append("image placement is unregistered in the figure manifest")
                boxes = [row]
            for box in boxes:
                box["status"] = "fail" if box["reasons"] else "pass"
                if box["reasons"]:
                    findings.append(f"image {number} figure ratio: {json.dumps(box, ensure_ascii=False)}")
            info["box_ratio"] = {"status": "fail" if any(box["reasons"] for box in boxes) else "pass",
                                 "panels": boxes}
        try:
            extents = xp(node, "./wp:extent")
            if extents:
                w, h = [int(extents[0].get(dim)) / 36000 for dim in ("cx", "cy")]
            else:
                style = dict(pair.split(":", 1) for pair in node.get("style", "").split(";") if ":" in pair)
                w, h = (length_mm(style[dim]) for dim in ("width", "height"))
            if min(w, h) <= 0:
                raise ValueError("nonpositive placed extent")
            info.update(width_mm=w, height_mm=h)
            asset = by_id.get(number, {})
            target = targets[0][0] if targets and not targets[0][1] else None
            if target in parts:
                info["sha256"] = hashlib.sha256(parts[target]).hexdigest()
            if asset.get("embedded_sha256") and info.get("sha256") != asset["embedded_sha256"].lower():
                findings.append(f"image {number}: embedded SHA-256 differs from the asset manifest")
            if asset.get("placed_width_mm") is not None:
                if abs(w - float(asset["placed_width_mm"])) > args.width_tolerance_mm:
                    findings.append(f"image {number}: width {w:.2f} mm differs from target {asset['placed_width_mm']} mm")
            if asset.get("placed_height_mm") is not None:
                if abs(h - float(asset["placed_height_mm"])) > args.width_tolerance_mm:
                    findings.append(f"image {number}: height {h:.2f} mm differs from target {asset['placed_height_mm']} mm")
            source = asset.get("svg")
            svg_ref = node.xpath('.//*[local-name()="svgBlip"]/@*[local-name()="embed"]')
            svg_target = rels.get(svg_ref[0], (None, False))[0] if svg_ref else None
            svg = (xml((args.asset_dir / source).read_bytes()) if source else
                   xml(parts[svg_target]) if svg_target in parts else
                   xml(parts[target]) if target in parts and target.lower().endswith(".svg") else None)
            declared_min = asset.get("source_min_pt")
            explicit_width = asset.get("source_width_mm")
            if svg is not None:
                source_w, source_min = svg_typography(svg, explicit_width, declared_min)
            elif explicit_width is not None and declared_min is not None:
                source_w, source_min = float(explicit_width), float(declared_min)
            else:
                if args.require_figure_typography and not asset.get("no_text"):
                    findings.append(f"image {number}: provide SVG or measured source width and minimum font")
                if asset.get("no_text"):
                    info["typography"] = "no text declared"
                continue
            crop = xp(node, ".//a:srcRect")
            cropped = any(int(v) for rectangle in crop for v in rectangle.attrib.values())
            placed_scale = asset.get("placement_font_scale")
            if cropped and placed_scale is None:
                raise ValueError("cropped image requires reviewed placement_font_scale")
            if placed_scale is None:
                if svg is not None and svg.get("height"):
                    source_h = length_mm(svg.get("height"))
                    if source_h <= 0 or not math.isclose(h / source_h, w / source_w, rel_tol=0.005):
                        raise ValueError("nonuniform placement requires reviewed placement_font_scale")
                placed_scale = w / source_w
            if not all(math.isfinite(v) and v > 0 for v in (source_w, source_min, placed_scale)):
                raise ValueError("source size, font and scale must be positive")
            effective = source_min * placed_scale
            minimum = float(asset.get("min_effective_pt", args.min_effective_pt))
            if not math.isfinite(minimum) or minimum <= 0:
                raise ValueError("min_effective_pt must be finite and positive")
            info.update(source_width_mm=source_w, source_min_pt=source_min,
                        effective_min_pt=effective, typography="measured", threshold_pt=minimum)
            if effective + 1e-6 < minimum:
                findings.append(f"image {number}: effective font {effective:.3f} pt < {minimum:g} pt")
        except (OSError, E.XMLSyntaxError, ValueError, TypeError, KeyError, ZeroDivisionError) as error:
            findings.append(f"image {number}: {error}")
    for number in sorted(by_id.keys() - set(range(1, len(images) + 1))):
        findings.append(f"asset manifest image index {number} has no placement")
    if figure_entries is not None:
        for index in sorted(figure_entries.keys() - set(range(1, len(images) + 1))):
            findings.append(f"figure_id {figure_entries[index]['figure_id']!r}: image index {index} has no placement")
        # Picture-bearing elements outside the placement inventory have no reliable extent.
        inventory = set(nodes)
        for image in xp(root, ".//a:blip | .//v:imagedata | .//v:image"):
            ancestors = list(image.iterancestors())
            if any(parent in inventory or parent.tag in (q("w", "object"), q("mc", "Fallback"))
                   for parent in ancestors):
                continue
            findings.append(f"{location(image)}: embedded image outside a supported Word placement")
    return images


def audit(args):
    parts = read_package(args.docx)
    issues, terms, namespaces, images = [], [], {}, []
    math_objects, citations, bibliography_fields = 0, 0, 0
    inventory, notes, warnings = [], [], []
    all_citation_ids = set()
    roots = {name: xml(blob) for name, blob in parts.items() if STORY.fullmatch(name)}
    ratio_entries = (figure_entries(args.figure_manifest, roots, issues)
                     if getattr(args, "figure_dir", None) is not None else None)
    root = roots[DOC]
    if root.tag != q("w", "document"):
        raise ValueError("Expected transitional WordprocessingML document root")
    bookmark_names = set(xp(root, ".//w:bookmarkStart/@w:name"))
    root_fields, _ = scan_fields(root)
    biblical = [f for f in root_fields if re.match(r"ADDIN\s+ZOTERO_BIBL\b", f.code, re.I)]
    ref_start, ref_end = reference_section(root, biblical, args.references_pattern, args.after_references)
    blocks = list(root.find(q("w", "body")))
    for part, tree in roots.items():
        inventory.extend(table_inventory(tree, part))
        for candidate in inventory:
            if candidate["part"] == part and candidate["kind"] == "ambiguous":
                warnings.append(dict(rule="ambiguous_layout", **candidate))
        notes.extend(dict(part=part, label=label, location=location(node), prefix=visible(node)[:60])
                     for label, node, size in table_regions(tree, args.note_pattern) if size == 17)
        warnings.extend(candidates(tree, part, args.note_pattern))
        namespaces[part] = {"nsmap": {key or "(default)": val for key, val in tree.nsmap.items()},
                            "mc_ignorable": tree.get(q("mc", "Ignorable"))}
        issues.extend(f"{part}: {i}" for i in namespace_errors(tree))
        fields, errors = scan_fields(tree)
        issues.extend(f"{part}: {i}" for i in errors)
        rels = relationships(parts, part)
        for rel_id, (target, external) in rels.items():
            if not external and target not in parts:
                issues.append(f"{part}: relationship {rel_id} targets missing {target}")
        for node in tree.iter():
            for key, target in node.attrib.items():
                if key.startswith("{" + NS["r"] + "}") and target not in rels:
                    issues.append(f"{part} {location(node)}: missing relationship {target}")
        starts = Counter(xp(tree, ".//w:bookmarkStart/@w:id"))
        ends = Counter(xp(tree, ".//w:bookmarkEnd/@w:id"))
        if starts != ends or any(count > 1 for count in starts.values()):
            issues.append(f"{part}: unpaired or duplicate bookmarks")
        math_objects += len(xp(tree, './/o:OLEObject[starts-with(@ProgID,"Equation.DSMT")]'))
        for f in fields:
            if re.match(r"ADDIN\s+ZOTERO_BIBL\b", f.code, re.I):
                bibliography_fields += 1
                if (not f.simple and f.separate is None) or not f.result.strip():
                    issues.append(f"{part} {location(f.start)}: empty Zotero bibliography field")
            match = re.match(r'(?:REF|PAGEREF|NOTEREF)\s+(?:"([^"]+)"|(\S+))', f.code, re.I)
            if match and (match[1] or match[2]) not in bookmark_names:
                issues.append(f"{part} {location(f.start)}: missing bookmark {match[1] or match[2]}")
            if re.match(r"ADDIN\s+ZOTERO_ITEM\b", f.code, re.I):
                citations += 1
                try:
                    payload = json.loads(f.code[f.code.index("{"):])
                    ident = payload["citationID"]
                    if not isinstance(ident, str) or not ident or ident in all_citation_ids:
                        raise ValueError("missing or duplicate citationID")
                    all_citation_ids.add(ident)
                    if not isinstance(payload["citationItems"], list) or not payload["citationItems"]:
                        raise ValueError("empty citationItems")
                    if getattr(args, "require_zotero_uris", False):
                        for item in payload["citationItems"]:
                            uris = item.get("uris") if isinstance(item, dict) else None
                            if not isinstance(uris, list) or not uris or any(not isinstance(u, str) or not u.strip() for u in uris):
                                raise ValueError("missing Zotero URI")
                    if (not f.simple and f.separate is None) or not f.result.strip():
                        raise ValueError("empty citation cache")
                except (ValueError, KeyError, TypeError) as error:
                    issues.append(f"{part} {location(f.start)}: invalid Zotero field: {error}")
        issues.extend(f"{part}: {i}" for i in table_issues(tree, args.note_pattern, args.font))
        for paragraph in xp(tree, ".//w:p"):
            found = BROKEN.search(visible(paragraph))
            if found:
                issues.append(f"{part} {location(paragraph)}: {found[0]}")
        sections = (blocks[:ref_start] + blocks[ref_end:]) if part == DOC else [tree]
        for section in sections:
            paragraphs = [section] if section.tag == q("w", "p") else xp(section, ".//w:p")
            for paragraph in paragraphs:
                for term, pattern in args.terms.items():
                    found = pattern.search(visible(paragraph))
                    if found:
                        terms.append({"part": part, "location": location(paragraph),
                                      "rule": term, "match": found[0]})
        story_entries = ratio_entries.get(part, {}) if ratio_entries is not None else None
        for info in audit_images(tree, rels, parts, args if part == DOC else args.without_assets,
                                 issues, story_entries):
            images.append({"part": part, **info})
    count = abstract_words(blocks, args)
    if count is None and args.require_abstract:
        issues.append("Abstract heading not found")
    if count is not None and (count == 0 or count > args.abstract_max):
        issues.append(f"Abstract estimated words {count}; expected 1–{args.abstract_max}")
    if args.fail_terms:
        issues.extend(f"{hit['part']} {hit['location']}: term {hit['match']!r}" for hit in terms)
    return {"status": "fail" if issues else "pass", "abstract_words_estimate": count,
            "math_type_ole_count": math_objects, "zotero_citation_count": citations,
            "zotero_bibliography_fields": bibliography_fields,
            "bibliography_entry_paragraphs": bibliography_count(biblical, blocks, ref_start, ref_end),
            "table_inventory": inventory, "table_counts": dict(Counter(r["kind"] for r in inventory)),
            "note_count": len(notes), "note_matches": notes, "warnings": warnings,
            "namespaces": namespaces, "images": images, "term_candidates": terms, "findings": issues}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("docx", type=Path)
    parser.add_argument("--json", nargs="?", const="-", metavar="PATH", help="JSON to stdout or a new file")
    parser.add_argument("--assets", type=Path, help="figure manifest scoped to the main story")
    parser.add_argument("--figure-manifest", type=Path, help="enable the dual-end per-box aspect-ratio gate")
    parser.add_argument("--box-ratio-min", type=float, default=0.82)
    parser.add_argument("--box-ratio-max", type=float, default=0.88)
    parser.add_argument("--terms", type=Path, help="JSON object mapping term labels to regexes")
    parser.add_argument("--fail-terms", action="store_true")
    parser.add_argument("--require-figure-typography", action="store_true")
    parser.add_argument("--min-effective-pt", type=float, default=8.5)
    parser.add_argument("--width-tolerance-mm", type=float, default=0.15)
    parser.add_argument("--abstract-max", type=int, default=250)
    parser.add_argument("--require-zotero-uris", action="store_true", help="require URI lists for all Zotero citation items")
    parser.add_argument("--require-abstract", action="store_true")
    parser.add_argument("--abstract-pattern", default=ABSTRACT, type=regex_arg)
    parser.add_argument("--abstract-end", default=ABSTRACT_END, type=regex_arg)
    parser.add_argument("--references-pattern", default=REFERENCES, type=regex_arg)
    parser.add_argument("--after-references", default=AFTER_REFERENCES, type=regex_arg)
    parser.add_argument("--note-pattern", default=NOTE, type=regex_arg)
    parser.add_argument("--font", default="Times New Roman")
    args = parser.parse_args()
    try:
        asset_path = args.assets
        args.assets = get_json(asset_path) if asset_path else {}
        args.asset_dir = asset_path.resolve().parent if asset_path else Path.cwd()
        args.figure_dir = args.figure_manifest.resolve().parent if args.figure_manifest else None
        if args.figure_dir is not None:
            args.figure_manifest = get_json(args.figure_manifest)
            if not (0 < args.box_ratio_min <= args.box_ratio_max < math.inf):
                raise ValueError("box ratio bounds must be finite, positive and ordered")
        if args.abstract_max < 1 or not math.isfinite(args.min_effective_pt) or args.min_effective_pt <= 0:
            raise ValueError("Abstract limit and minimum effective font must be positive")
        args.terms = {name: re.compile(regex, re.I)
                      for name, regex in (get_json(args.terms) if args.terms else DEFAULT_TERMS).items()}
        args.without_assets = argparse.Namespace(**vars(args))
        args.without_assets.assets = {}
        result = audit(args)
        if args.json is None:
            print(f"{result['status']}: {len(result['images'])} images, "
                  f"{result['math_type_ole_count']} MathType OLE, {result['zotero_citation_count']} Zotero citations, "
                  f"{result['bibliography_entry_paragraphs']} bibliography paragraphs, "
                  f"abstract {result['abstract_words_estimate']} estimated words")
            for detail in result["findings"]:
                print(detail, file=sys.stderr)
        else:
            report(result, args.json)
        return int(result["status"] == "fail")
    except Exception as error:
        print(f"{parser.prog}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

