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


def table_regions(root, note_pattern):
    for number, table in enumerate(xp(root, ".//w:tbl"), 1):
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


def audit_images(root, rels, parts, args, findings):
    images = []
    entries = [entry for entry in args.assets.get("figures", []) if entry.get("word_image_index") is not None]
    by_id = {entry["word_image_index"]: entry for entry in entries}
    if len(by_id) != len(entries) or any(type(index) is not int or index < 1 for index in by_id):
        raise ValueError("Asset image indices must be unique positive integers")
    nodes = xp(root, ".//wp:inline[.//a:blip and not(ancestor::mc:Fallback)] | "
                     ".//wp:anchor[.//a:blip and not(ancestor::mc:Fallback)] | "
                     ".//v:shape[v:imagedata and not(ancestor::w:object) and not(ancestor::mc:Fallback)]")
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
            info.update(source_width_mm=source_w, source_min_pt=source_min,
                        effective_min_pt=effective, typography="measured", threshold_pt=minimum)
            if effective + 1e-6 < minimum:
                findings.append(f"image {number}: effective font {effective:.3f} pt < {minimum:g} pt")
        except (OSError, E.XMLSyntaxError, ValueError, TypeError, KeyError, ZeroDivisionError) as error:
            findings.append(f"image {number}: {error}")
    for number in sorted(by_id.keys() - set(range(1, len(images) + 1))):
        findings.append(f"asset manifest image index {number} has no placement")
    return images


def audit(args):
    parts = read_package(args.docx)
    issues, terms, namespaces, images = [], [], {}, []
    math_objects, citations, bibliography_fields = 0, 0, 0
    all_citation_ids = set()
    roots = {name: xml(blob) for name, blob in parts.items() if re.fullmatch(
        r"word/(?:document|header\d+|footer\d+|footnotes|endnotes|comments)\.xml", name)}
    root = roots[DOC]
    if root.tag != q("w", "document"):
        raise ValueError("Expected transitional WordprocessingML document root")
    bookmark_names = set(xp(root, ".//w:bookmarkStart/@w:name"))
    root_fields, _ = scan_fields(root)
    biblical = [f for f in root_fields if re.match(r"ADDIN\s+ZOTERO_BIBL\b", f.code, re.I)]
    ref_start, ref_end = reference_section(root, biblical, args.references_pattern, args.after_references)
    blocks = list(root.find(q("w", "body")))
    for part, tree in roots.items():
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
                    if not payload["citationItems"]:
                        raise ValueError("empty citationItems")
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
        for info in audit_images(tree, rels, parts, args if part == DOC else args.without_assets, issues):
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
            "namespaces": namespaces, "images": images, "term_candidates": terms, "findings": issues}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("docx", type=Path)
    parser.add_argument("--json", nargs="?", const="-", metavar="PATH", help="JSON to stdout or a new file")
    parser.add_argument("--assets", type=Path, help="figure manifest scoped to the main story")
    parser.add_argument("--terms", type=Path, help="JSON object mapping term labels to regexes")
    parser.add_argument("--fail-terms", action="store_true")
    parser.add_argument("--require-figure-typography", action="store_true")
    parser.add_argument("--min-effective-pt", type=float, default=8.5)
    parser.add_argument("--width-tolerance-mm", type=float, default=0.15)
    parser.add_argument("--abstract-max", type=int, default=250)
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

