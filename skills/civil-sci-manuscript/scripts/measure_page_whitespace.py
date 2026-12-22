"""Measure Word page-bottom whitespace from EMF pages or an existing PDF.

Write a full-size QA PDF, page montage and JSON measurements. Exit 0 for
passed pages, 1 for threshold/empty-body failures, and 2 for unusable inputs.
"""

import argparse
import hashlib
from collections import Counter
from io import BytesIO
import json
import math
import os
from pathlib import Path
import re
import struct
import sys

from PIL import Image, ImageDraw
import pymupdf


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def emf_frame(path):
    with path.open("rb") as stream:
        header = stream.read(44)
    if len(header) != 44 or header[:4] != b"\x01\0\0\0" or header[40:] != b" EMF":
        raise ValueError(f"Invalid enhanced metafile: {path.name}")
    left, top, right, bottom = struct.unpack_from("<4i", header, 24)
    width, height = [(finish - start) * 72 / 2540 for start, finish in ((left, right), (top, bottom))]
    if min(width, height) <= 0:
        raise ValueError(f"Missing physical EMF frame: {path.name}")
    return width, height


def check_size(number, actual, expected):
    # Both dimensions in pt. Same tolerance as the Word COM exporter.
    for measured, declared in zip(actual, expected, strict=True):
        if not math.isfinite(declared) or abs(measured - declared) > 3:
            raise ValueError(f"Page {number}: physical size {actual} differs from {expected} pt")


def emf_pages(directory, manifest):
    files = list(directory.glob("*.emf"))
    if not files:
        raise ValueError("No EMF pages found")
    manifest = manifest or (directory / "pages.json" if (directory / "pages.json").is_file() else None)
    if manifest:
        pages = read_json(manifest)["canvas"]
        for entry in pages:
            number = entry["number"]
            if "file" not in entry:
                matches = [file.name for file in files if re.search(rf"(?<!\d)0*{number}(?=\.emf$)", file.name, re.I)]
                if len(matches) != 1:
                    raise ValueError(f"Cannot match manifest page {number} to one EMF")
                entry["file"] = matches[0]
        if Counter(entry["file"] for entry in pages) != Counter(file.name for file in files):
            raise ValueError("EMF file inventory differs from the page manifest")
    else:
        def page_of(file):
            match = re.search(r"(\d+)$", file.stem)
            if not match:
                raise ValueError(f"No page index on {file.name}")
            return int(match[1])
        pages = []
        for file in files:
            width, height = emf_frame(file)
            pages.append({"number": page_of(file), "file": file.name, "width": width, "height": height})
    pages.sort(key=lambda item: item["number"])
    if [item["number"] for item in pages] != list(range(1, len(pages) + 1)):
        raise ValueError("Page numbering must be contiguous from 1")
    for entry in pages:
        frame = emf_frame(directory / entry["file"])
        width, height = float(entry["width"]), float(entry["height"])
        if min(width, height) <= 0 or not math.isclose(width / height, frame[0] / frame[1], rel_tol=0.025):
            raise ValueError(f"Page {entry['number']}: EMF and declared page aspect ratios differ")
        check_size(entry["number"], frame, (width, height))
    return pages


def open_input(args):
    if args.input.is_file():
        if args.manifest:
            pages = read_json(args.manifest)["canvas"]
        else:
            pages = None
        pdf = pymupdf.open(args.input)
        if not pdf.is_pdf or pdf.needs_pass or not pdf.page_count:
            pdf.close()
            raise ValueError("Expected a nonempty readable PDF")
        if pages is None:
            pages = [{"number": i + 1} for i in range(pdf.page_count)]
        if [item["number"] for item in pages] != list(range(1, pdf.page_count + 1)):
            pdf.close()
            raise ValueError("PDF page indices differ from the page manifest")
        try:
            for page, entry in zip(pdf, pages, strict=True):
                if "width" in entry or "height" in entry:
                    check_size(entry["number"], (page.rect.width, page.rect.height),
                               (float(entry["width"]), float(entry["height"])))
        except Exception:
            pdf.close()
            raise
        return pdf, pages
    if not args.input.is_dir():
        raise ValueError("Input must be an EMF directory or a PDF")
    if os.name != "nt":
        raise ValueError("EMF rasterization requires Windows; PDF analysis is portable")
    pages = emf_pages(args.input, args.manifest)
    pdf = pymupdf.open()
    try:
        for entry in pages:
            with Image.open(args.input / entry["file"]) as vector:
                vector.load(dpi=args.dpi)
                page = pdf.new_page(width=entry["width"], height=entry["height"])
                width = round(page.rect.width * args.dpi / 72)
                height = round(page.rect.height * args.dpi / 72)
                raster = vector.convert("RGB").resize((width, height), Image.Resampling.LANCZOS)
                buffer = BytesIO()
                raster.save(buffer, "PNG")
            page.insert_image(page.rect, stream=buffer.getvalue(), keep_proportion=False)
        return pdf, pages
    except Exception:
        pdf.close()
        raise


def rectangle(value):
    if isinstance(value, str):
        value = value.split(",")
    values = list(map(float, value))
    if len(values) != 4 or not all(math.isfinite(i) and i >= 0 for i in values):
        raise ValueError("Provide four nonnegative distances in PDF points")
    return values


def margins_for(args, entry, page):
    margins = entry.get("margins")
    if args.margins_pt is not None:
        return args.margins_pt
    if margins:
        return [float(margins[name]) for name in ("left", "top", "right", "bottom")]
    return [page.rect.width * 0.07, page.rect.height * 0.07] * 2


def ink_tail(page, margins, masks, args):
    left, top, right, bottom = margins
    box = page.rect
    region = pymupdf.Rect(box.x0 + left, box.y0 + top, box.x1 - right, box.y1 - bottom)
    if region.is_empty:
        raise ValueError(f"Page {page.number + 1}: margins leave an empty body region")
    zoom = args.dpi / 72
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY, clip=region, alpha=False)
    gray = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    draw = ImageDraw.Draw(gray)
    for mask in masks:
        a, b, c, d = rectangle(mask)
        if c <= a or d <= b:
            raise ValueError(f"Page {page.number + 1}: mask has zero or negative area")
        draw.rectangle((round(a * zoom) - pix.x, round(b * zoom) - pix.y,
                        round(c * zoom) - pix.x, round(d * zoom) - pix.y), fill=255)
    ink = gray.point([1 if index < args.ink_cutoff else 0 for index in range(256)])
    bounds = ink.getbbox()
    # A tiny isolated header/footer can be a folio. Do not remove real content
    # without a caller-reviewed mask or silently treat a guess as a blank page.
    possible_folio = bool(bounds and (bounds[2] - bounds[0]) <= zoom * 60
                          and (bounds[3] - bounds[1]) <= zoom * 22
                          and (bounds[1] >= pix.height * .88 or bounds[3] <= pix.height * .12))
    binary = ink.tobytes()
    pixels = pix.width
    tail = next((i for i in range(pix.height - 1, -1, -1)
                 if sum(binary[i * pixels:(i + 1) * pixels]) >= args.min_ink_pixels), None)
    if tail is None:
        return None, region, False
    return min(region.y1, (pix.y + tail + 1) / zoom), region, possible_folio


def parse_pages(value, count):
    if value is None:
        return set(range(1, count + 1))
    indices = set()
    for fragment in value.split(","):
        numbers = list(map(int, fragment.split("-")))
        start, end = (numbers[0], numbers[-1])
        if len(numbers) > 2 or not 1 <= start <= end <= count:
            raise ValueError(f"Invalid page selection {fragment!r} for {count} pages")
        indices.update(range(start, end + 1))
    return indices


def make_montage(pdf, rows, columns, path):
    width, height, label = 195, 240, 22
    cols = min(columns, len(rows))
    grid = Image.new("RGB", (cols * width, math.ceil(len(rows) / cols) * (height + label)), "#e5e8eb")
    draw = ImageDraw.Draw(grid)
    for index, row in enumerate(rows):
        page = pdf[index]
        zoom = min((width - 10) / page.rect.width, (height - 8) / page.rect.height)
        raster = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        thumb = Image.frombytes("RGB", (raster.width, raster.height), raster.samples)
        x, y = index % cols * width, index // cols * (height + label)
        grid.paste(thumb, (x + (width - thumb.width) // 2, y + 4))
        value = row["blank_fraction"]
        text = f"{value:.1%}" if value is not None else "no body ink"
        draw.text((x + 8, y + height), f"Page {index + 1}  |  {text}", fill="#171b1f")
    grid.save(path)


def measure(pdf, manifest, args):
    mask_map = read_json(args.masks) if args.masks else {}
    selected = parse_pages(args.check_pages, pdf.page_count)
    rows = []
    for page, entry in zip(pdf, manifest, strict=True):
        index = page.number + 1
        margins = margins_for(args, entry, page)
        masks = list(mask_map.get("all", [])) + list(mask_map.get(str(index), []))
        tail, body, folio = ink_tail(page, margins, masks, args)
        start, end = (body.y0, body.y1) if args.basis == "body" else (page.rect.y0, page.rect.y1)
        blank = max(0, end - tail) / (end - start) if tail is not None else None
        state = ("unscored" if index not in selected else "empty" if tail is None else
                 "fail" if blank > args.max_blank_pct else "pass")
        rows.append({"page": index, "width_pt": page.rect.width, "height_pt": page.rect.height,
                     "body_clip_pt": list(body), "last_ink_y_pt": tail, "possible_folio_only": folio, "blank_fraction": blank, "status": state})
    scored = [row for row in rows if row["status"] != "unscored"]
    maximum = max((row["blank_fraction"] for row in scored if row["blank_fraction"] is not None), default=None)
    blank_pages = [row["page"] for row in rows if row["last_ink_y_pt"] is None]
    failed = any(row["status"] in ("fail", "empty") for row in scored) or (args.check_all_blank and blank_pages)
    meta = args.manifest or (args.input / "pages.json" if args.input.is_dir() else None)
    sources = [args.input] if args.input.is_file() else [args.input / entry["file"] for entry in manifest]
    sources.extend(p for p in (meta, args.masks) if p and p.is_file())
    hashes = {}
    for path in sources:
        with path.open("rb") as stream:
            sha = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1048576), b""):
                sha.update(chunk)
            hashes[str(path.resolve())] = sha.hexdigest()
    return {"status": "fail" if failed else "pass", "blank_candidates": blank_pages,
            "folio_candidates": [row["page"] for row in rows if row["possible_folio_only"]],
            "input": str(args.input.resolve()), "source_sha256": hashes,
            "manifest": str(meta.resolve()) if meta and meta.is_file() else None,
            "ink_cutoff": args.ink_cutoff, "min_ink_pixels": args.min_ink_pixels,
            "masks": mask_map, "margins_pt": args.margins_pt,
            "check_pages": sorted(selected), "check_all_blank": args.check_all_blank,
            "basis": args.basis, "max_blank_fraction": maximum,
            "threshold": args.max_blank_pct, "dpi": args.dpi, "pages": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="EMF directory or PDF")
    parser.add_argument("--out-dir", type=Path, required=True, help="new output directory")
    parser.add_argument("--manifest", type=Path, help="page canvas and section margins JSON")
    parser.add_argument("--max-blank-pct", type=float, default=0.35, help="fraction in [0,1]")
    parser.add_argument("--basis", choices=("page", "body"), default="page")
    parser.add_argument("--check-all-blank", action="store_true", help="fail on zero ink even outside threshold pages")
    parser.add_argument("--check-pages", help="comma-separated physical page numbers/ranges, e.g. 1-4,7")
    parser.add_argument("--margins-pt", type=rectangle, help="left,top,right,bottom distances, excluding margin line numbers")
    parser.add_argument("--masks", type=Path, help='JSON "all" and/or page-number arrays of [x0,y0,x1,y1] in points')
    parser.add_argument("--dpi", type=int, default=144)
    parser.add_argument("--ink-cutoff", type=int, default=175)
    parser.add_argument("--min-ink-pixels", type=int, default=3)
    parser.add_argument("--columns", type=int, default=5)
    args = parser.parse_args()
    if not (0 <= args.max_blank_pct <= 1 and 36 <= args.dpi <= 600
            and 1 <= args.ink_cutoff <= 255 and args.min_ink_pixels >= 1 and args.columns >= 1):
        parser.error("Threshold, DPI, ink cutoff, ink pixels or columns are outside supported ranges")
    try:
        if args.out_dir.exists():
            raise FileExistsError(f"Output directory already exists: {args.out_dir}")
        pdf, manifest = open_input(args)
        with pdf:
            result = measure(pdf, manifest, args)
            args.out_dir.mkdir()
            pdf.save(args.out_dir / "qa-pages.pdf", deflate=True, garbage=3)
            make_montage(pdf, result["pages"], args.columns, args.out_dir / "page-montage.png")
            (args.out_dir / "whitespace.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        if result["blank_candidates"]:
            print("Blank candidates:", result["blank_candidates"], file=sys.stderr)
        counts = Counter(page["status"] for page in result["pages"])
        print(f"{len(result['pages'])} pages; {dict(counts)}; max blank fraction={result['max_blank_fraction']}")
        for page in result["pages"]:
            if page["status"] in ("fail", "empty"):
                print(f"Page {page['page']}: {page['status']} (blank fraction {page['blank_fraction']})", file=sys.stderr)
        return int(result["status"] == "fail")
    except Exception as error:
        print(f"{parser.prog}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

