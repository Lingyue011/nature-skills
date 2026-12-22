"""Probe a Zotero library, ingest an approved DOI, or transplant Word field caches.

Exit 0 for success, 1 for failed identity/integrity gates, 2 for input/runtime
errors. SQLite is accessed only through a standalone, immutable read-only copy.
"""

import argparse
from collections import Counter
from copy import deepcopy
import http.client
import ipaddress
import json
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request
import uuid

from lxml import etree as E

from audit_docx_health import (
    DOC, NS, atomic_package, get_json, location, q, read_package, relationships,
    report, scan_fields, serialize, signature, visible, xml, xp,
)

CUSTOM = "docProps/custom.xml"
CP = "http://schemas.openxmlformats.org/officeDocument/2006/custom-properties"
VT = "http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes"
CITATION = re.compile(r"^ADDIN\s+ZOTERO_ITEM\s+CSL_CITATION\b", re.I)
BIBL = re.compile(r"^ADDIN\s+ZOTERO_BIBL\b", re.I)
ALIASES = {
    "Engineering Structures": ("eng struct", "01410296"),
    "Thin-Walled Structures": ("thin walled struct", "02638231"),
    "Journal of Constructional Steel Research": ("j constr steel res", "0143974X"),
    "Journal of Building Engineering": ("j build eng", "23527102"),
    "Earthquake Engineering & Structural Dynamics": ("earthq eng struct dyn", "00988847", "10969845"),
    "Journal of Structural Engineering": ("j struct eng", "07339445", "1943541X"),
}


class GateError(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class LocalAPI:
    def __init__(self, base, library, timeout, connector=False):
        url = urlsplit(base)
        try:
            loopback = url.hostname == "localhost" or ipaddress.ip_address(url.hostname).is_loopback
        except ValueError:
            loopback = False
        if (not loopback or url.scheme != "http" or url.username or url.password
                or url.path not in ("", "/") or url.query or url.fragment):
            raise ValueError("--base must be an HTTP loopback origin")
        self.base = base.rstrip("/")
        self.library = library
        self.timeout = timeout
        self.headers = {"Accept": "application/json", "Zotero-API-Version": "3"}
        if connector:
            self.headers["X-Zotero-Connector-API-Version"] = "3"
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, route, query=None, payload=None):
        endpoint = self.base + route
        if query:
            endpoint += "?" + urlencode(query)
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = dict(self.headers)
        if body is not None:
            headers["Content-Type"] = "application/json"
        with self.opener.open(Request(endpoint, data=body, headers=headers), timeout=self.timeout) as response:
            raw = response.read()
            return json.loads(raw) if raw else None, response.headers

    def items(self, limit, collection=None, term=None):
        route = self.library + (f"/collections/{quote(collection, safe='')}" if collection else "") + "/items/top"
        items, offset, total = [], 0, None
        while limit is None or len(items) < limit:
            page_limit = min(100, limit - len(items)) if limit is not None else 100
            query = {"limit": page_limit, "start": offset, "sort": "dateAdded", "direction": "asc"}
            if term:
                query["q"] = term
                query["qmode"] = "everything"
            batch, headers = self.request(route, query)
            if not isinstance(batch, list):
                raise ValueError("Zotero items response must be an array")
            raw_total = headers.get("Total-Results")
            if raw_total is not None:
                observed = int(raw_total)
                if total is not None and observed != total:
                    raise GateError("Zotero item count changed during paging")
                total = observed
            items.extend(row.get("data", row) for row in batch)
            offset += len(batch)
            if not batch or (total is not None and offset >= total) or (total is None and len(batch) < page_limit):
                break
        return items, total


def doi_key(value):
    return re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", unquote(str(value or "")).strip(),
                  flags=re.I).casefold()


def journal_key(value):
    value = str(value or "").casefold().replace("&", " and ")
    compact = re.sub(r"[^a-z0-9]", "", value)
    if re.fullmatch(r"\d{7}[\dx]", compact):
        return compact
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


def journal_counts(rows, journals, aliases):
    measures = Counter()
    seen = set()
    for row in rows:
        item_id = doi_key(row.get("DOI")) or (row.get("key") or id(row))
        if item_id in seen:
            continue
        seen.add(item_id)
        values = {journal_key(row.get(field)) for field in ("publicationTitle", "journalAbbreviation")}
        values.update(journal_key(issn) for issn in re.findall(r"\d{4}-?\d{3}[\dXx]", row.get("ISSN") or ""))
        for name in journals:
            options = {journal_key(alias) for alias in (name, *ALIASES.get(name, ()), *aliases.get(name, ()))}
            if values & options:
                measures[name] += 1
    return {"sample_records": len(rows), "unique_sample_records": len(seen),
            "journal_counts": {name: measures[name] for name in journals}}


def read_sqlite_copy(path, count, library_id, collection, snapshot_dir):
    """Create a transient consistent copy from a quiescent standalone database."""
    sidecars = [path.with_name(path.name + suffix) for suffix in ("-wal", "-journal")]
    def assert_standalone():
        if any(file.exists() and file.stat().st_size for file in sidecars):
            raise GateError("SQLite has a live WAL/journal; supply an offline standalone snapshot or use the API")
    assert_standalone()
    with tempfile.TemporaryDirectory(dir=snapshot_dir) as folder:
        copy = Path(folder) / "snapshot.sqlite"
        stamp = path.stat()
        source = path.read_bytes()
        assert_standalone()
        if path.stat().st_mtime_ns != stamp.st_mtime_ns or path.read_bytes() != source:
            raise GateError("SQLite changed during read; provide a consistent standalone snapshot")
        assert_standalone()
        copy.write_bytes(source)
        connection = sqlite3.connect(copy.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            connection.execute("PRAGMA query_only=ON")
            conditions = ["NOT EXISTS (SELECT 1 FROM deletedItems d WHERE d.itemID=i.itemID)",
                          "t.typeName NOT IN ('attachment','note','annotation')", "i.libraryID=?"]
            parameters = [library_id]
            if collection:
                conditions.append("EXISTS (SELECT 1 FROM collectionItems ci JOIN collections c ON "
                                  "c.collectionID=ci.collectionID WHERE ci.itemID=i.itemID AND c.key=?)")
                parameters.append(collection)
            where = " AND ".join(conditions)
            item_sql = "SELECT i.itemID, i.key FROM items i JOIN itemTypesCombined t ON i.itemTypeID=t.itemTypeID WHERE " + where
            total = connection.execute("SELECT count(*) FROM (" + item_sql + ")", parameters).fetchone()[0]
            sql = ("WITH selected AS (" + item_sql + " ORDER BY i.itemID LIMIT ?) "
                   "SELECT s.key, f.fieldName, v.value FROM selected s LEFT JOIN itemData d ON d.itemID=s.itemID "
                   "LEFT JOIN fieldsCombined f ON f.fieldID=d.fieldID AND f.fieldName IN "
                   "('DOI','publicationTitle','journalAbbreviation','ISSN') "
                   "LEFT JOIN itemDataValues v ON v.valueID=d.valueID WHERE f.fieldName IS NOT NULL OR d.itemID IS NULL")
            items = {key: {"key": key} for _, key in connection.execute(item_sql + " ORDER BY i.itemID LIMIT ?",
                                                                       [*parameters, count or -1])}
            for key, name, value in connection.execute(sql, [*parameters, count or -1]):
                if name:
                    items[key][name] = value
            return list(items.values()), total
        finally:
            connection.close()


def probe(args):
    limit = args.limit if args.limit is not None else (None if args.journal else 1)
    aliases = get_json(args.aliases) if args.aliases else {}
    if args.db:
        rows, total = read_sqlite_copy(args.db, limit, args.db_library_id, args.collection, args.snapshot_dir)
        source = "sqlite-copy"
    else:
        try:
            rows, total = LocalAPI(args.base, args.library, args.timeout).items(limit, args.collection)
            source = "local-api"
        except (OSError, HTTPError, URLError, http.client.HTTPException) as error:
            detected = Path.home() / "Zotero" / "zotero.sqlite"
            if args.api_only or not detected.is_file():
                raise
            print(f"Local API unavailable ({error}); trying the default SQLite as a standalone snapshot", file=sys.stderr)
            rows, total = read_sqlite_copy(detected, limit, args.db_library_id, args.collection, args.snapshot_dir)
            source = "sqlite-copy"
    return {"source": source, "total_records": total, "complete": total is not None and total == len(rows),
            **journal_counts(rows, args.journal, aliases)}


def ingest(args):
    api = LocalAPI(args.base, "/api/users/0", args.timeout, connector=True)
    item = get_json(args.item)
    if not isinstance(item, dict) or not isinstance(item.get("title"), str) or not item["title"].strip():
        raise ValueError("--item must contain a title")
    doi = doi_key(item.get("DOI"))
    if not re.fullmatch(r"10\.\d{4,9}/\S+", doi):
        raise ValueError("--item must contain a valid DOI")
    if item.get("itemType") != "journalArticle":
        raise ValueError("DOI ingest currently accepts Zotero journalArticle metadata")
    allowed = {"itemType", "title", "creators", "abstractNote", "publicationTitle", "volume",
               "issue", "pages", "date", "series", "seriesTitle", "seriesText",
               "journalAbbreviation", "language", "DOI", "ISSN", "shortTitle", "url",
               "accessDate", "archive", "archiveLocation", "libraryCatalog", "callNumber",
               "rights", "extra", "tags"}
    if item.keys() - allowed:
        raise ValueError(f"Unsupported item fields: {', '.join(sorted(item.keys() - allowed))}")

    def duplicates():
        rows, _ = api.items(None)
        return [row["key"] for row in rows if doi_key(row.get("DOI")) == doi]

    existing = duplicates()
    if len(existing) > 1:
        raise GateError(f"DOI occurs on {len(existing)} local items; resolve the ambiguity before ingest")
    if existing:
        return {"status": "existing", "key": existing[0]}
    if not args.commit:
        return {"status": "preview", "eligible": True}
    addressing = {"sessionID": uuid.uuid4().hex,
                  "uri": "https://doi.org/" + quote(doi, safe="/"),
                  "items": [{**item, "DOI": doi, "attachments": [], "notes": []}]}
    try:
        api.request("/connector/saveItems", payload=addressing)
    except (OSError, HTTPError, URLError, http.client.HTTPException, ValueError) as error:
        print(f"Connector response uncertain ({error}); checking the library without resubmitting", file=sys.stderr)
    for retry in range(4):
        if retry:
            time.sleep(retry / 2)
        matches = duplicates()
        if len(matches) == 1:
            key = matches[0]
            readback, _ = api.request(f"/api/users/0/items/{quote(key, safe='')}")
            data = readback.get("data", readback)
            if doi_key(data.get("DOI")) == doi and data.get("key") == key:
                return {"status": "read_back", "key": key}
        if len(matches) > 1:
            raise GateError("Multiple DOI matches after ingest; inspect library before any further write")
    raise GateError("Connector item could not be uniquely read back; inspect the selected Zotero library and DOI")


def parse_citations(root):
    fields, problems = scan_fields(root)
    if problems:
        raise GateError(problems[0])
    citations, bibliography = {}, []
    for field in fields:
        if CITATION.match(field.code):
            payload = json.loads(field.code[field.code.index("{"):])
            ident = payload["citationID"]
            if not isinstance(ident, str) or not ident.strip() or ident in citations:
                raise GateError(f"Duplicate or missing citationID at {location(field.start)}")
            uri_lists = [item["uris"] for item in payload["citationItems"]]
            if not uri_lists or any(not isinstance(uris, list) or not uris or
                                    any(not isinstance(uri, str) or not uri.strip() for uri in uris) for uris in uri_lists):
                raise GateError(f"Missing Zotero URI identity in citation {ident}")
            identities = [(tuple(uris), *(item.get(k, "") for k in ("locator", "label", "prefix", "suffix")))
                          for item, uris in zip(payload["citationItems"], uri_lists, strict=True)]
            citations[ident] = (field, identities)
        elif BIBL.match(field.code):
            bibliography.append(field)
    return citations, bibliography


def run_span(field):
    if field.simple or field.nested or field.separate is None:
        raise GateError(f"{location(field.start)}: expected a flat complex citation field")
    start, end = (node.getparent() for node in (field.start, field.end))
    paragraph = start.getparent()
    if paragraph is not end.getparent() or paragraph.tag not in (q("w", "p"), q("w", "hyperlink")):
        raise GateError(f"{location(start)}: citation crosses containers")
    if any(len(xp(edge, "./*[not(self::w:rPr)]")) != 1 for edge in (start, end)):
        raise GateError(f"{location(start)}: field shares a boundary run with other content")
    span = list(paragraph)[paragraph.index(start):paragraph.index(end) + 1]
    if any(node.tag != q("w", "r") or any(child.tag not in {
        q("w", "rPr"), q("w", "fldChar"), q("w", "instrText"), q("w", "t"), q("w", "tab"), q("w", "br")
    } for child in node) for node in span):
        raise GateError(f"{location(start)}: citation includes content outside supported Word runs")
    return span


def transfer_citation(old, new):
    run_span(old)
    run_span(new)
    if not new.result.strip():
        raise GateError(f"{location(new.start)}: refreshed citation cache is empty")
    for field in (old, new):
        sep = field.separate.getparent()
        if len(xp(sep, "./*[not(self::w:rPr)]")) != 1 or sep.getparent() is not field.end.getparent().getparent():
            raise GateError(f"{location(sep)}: field separator must occupy its own run in the same container")
    if old.code == new.code and old.result == new.result:
        return
    old.instructions[0].text = new.code
    for instruction in old.instructions[1:]:
        instruction.text = ""
    separator = old.separate.getparent()
    end = old.end.getparent()
    source = new.separate.getparent()
    source_end = new.end.getparent()
    parent = separator.getparent()
    source_parent = source.getparent()
    if parent is not end.getparent() or source_parent is not source_end.getparent():
        raise GateError("Citation cache crosses containers")
    for node in list(parent)[parent.index(separator) + 1:parent.index(end)]:
        parent.remove(node)
    for node in list(source_parent)[source_parent.index(source) + 1:source_parent.index(source_end)]:
        end.addprevious(deepcopy(node))


def bibliography_span(field, container):
    def child(node):
        while node.getparent() is not container:
            node = node.getparent()
            if node is None:
                raise GateError("Bibliography field must occupy top-level body paragraphs")
        return node
    first, last = child(field.start), child(field.end)
    span = list(container)[container.index(first):container.index(last) + 1]
    if any(node.tag != q("w", "p") for node in span):
        raise GateError("Bibliography crosses a non-paragraph block")
    for node in span:
        if xp(node, ".//w:bookmarkStart | .//w:bookmarkEnd | .//w:object | .//w:drawing | "
                    ".//w:pict | .//w:sectPr | .//w:footnoteReference | .//w:endnoteReference | "
                    ".//w:commentRangeStart | .//w:commentRangeEnd | .//w:commentReference | .//w:sdt"):
            raise GateError("Bibliography span contains protected objects, marks or section properties")
    fragments = [text for node in span for text in xp(node, ".//w:t") if (text.text or "").strip()]
    if fragments != [text for text in field.cache if (text.text or "").strip()]:
        raise GateError("Bibliography boundary paragraphs contain text outside the field")
    return span


def custom_properties(parts, donor):
    if CUSTOM not in parts or CUSTOM not in donor:
        raise GateError("Both drafts must have Zotero custom properties. Seed the original with a live citation and bibliography")
    root, source = xml(parts[CUSTOM]), xml(donor[CUSTOM])
    before = signature(root)

    def prefs(node):
        values = {prop.get("name"): prop for prop in node if prop.get("name", "").startswith("ZOTERO_PREF_")}
        if len(values) != sum(prop.get("name", "").startswith("ZOTERO_PREF_") for prop in node):
            raise GateError("Duplicate Zotero preference names")
        if any(prop.tag != f"{{{CP}}}property" or len(prop) != 1
               or prop[0].tag != f"{{{VT}}}lpwstr" for prop in values.values()):
            raise GateError("Unrecognized Zotero preference property type")
        return values

    old, fresh = prefs(root), prefs(source)
    if not fresh:
        raise GateError("Refreshed input lacks ZOTERO_PREF_* values")
    pids = {int(prop.get("pid")) for prop in root}
    if len(pids) != len(root):
        raise GateError("Original custom property IDs are not unique")
    for name, prop in old.items():
        if name in fresh:
            prop[0].text = fresh[name][0].text
        else:
            root.remove(prop)
    next_pid = max({1, *pids}) + 1
    for name, prop in fresh.items():
        if name not in old:
            added = deepcopy(prop)
            added.set("pid", str(next_pid))
            next_pid += 1
            root.append(added)
    return serialize(root, before)


def transplant(args):
    if args.output.resolve() in (args.original.resolve(), args.refreshed.resolve()):
        raise GateError("Output must be a new staged file")
    original, donor = read_package(args.original), read_package(args.refreshed)
    clean, refreshed = xml(original[DOC]), xml(donor[DOC])
    before = signature(clean)
    old, old_bibs = parse_citations(clean)
    new, new_bibs = parse_citations(refreshed)
    if not old or list(old) != list(new) or any(old[ident][1] != new[ident][1] for ident in old):
        raise GateError("Citation order, IDs, URIs or locator/affixes differ")
    if len(old_bibs) != 1 or len(new_bibs) != 1:
        raise GateError("Each input needs exactly one live main-story bibliography")
    if not new_bibs[0].result.strip():
        raise GateError("Refreshed bibliography has an empty cache")
    old_body, new_body = (root.find(q("w", "body")) for root in (clean, refreshed))
    outgoing = bibliography_span(old_bibs[0], old_body)
    incoming = bibliography_span(new_bibs[0], new_body)
    old_rels, new_rels = relationships(original, DOC), relationships(donor, DOC)
    for parts, rels in ((original, old_rels), (donor, new_rels)):
        for name in ("footnotes", "endnotes"):
            target = f"word/{name}.xml"
            if target in parts and (target, False) not in rels.values():
                raise GateError(f"Detached {name} part")
    for paragraph in incoming:
        for node in paragraph.iter():
            for attr, ref in node.attrib.items():
                if attr.startswith("{" + NS["r"] + "}") and (ref not in old_rels or old_rels[ref] != new_rels.get(ref)):
                    raise GateError(f"Incoming bibliography uses an unmapped relationship: {ref}")
    for ident, (field, _) in old.items():
        transfer_citation(field, new[ident][0])
    for paragraph in incoming:
        outgoing[0].addprevious(deepcopy(paragraph))
    for paragraph in outgoing:
        old_body.remove(paragraph)
    changes = {DOC: serialize(clean, before), CUSTOM: custom_properties(original, donor)}

    def validate(package):
        actual, bibs = parse_citations(xml(package[DOC]))
        if (list(actual) != list(new)
                or any((actual[ident][0].code, actual[ident][0].result, actual[ident][1])
                       != (item.code, item.result, identity) for ident, (item, identity) in new.items())
                or len(bibs) != 1 or bibs[0].code != new_bibs[0].code or bibs[0].result != new_bibs[0].result):
            raise GateError("Staged field readback differs from refreshed donor")

    atomic_package(args.original, original, changes, args.output, validate)
    return {"status": "pass", "citations": len(old), "bibliography_fields": 1,
            "modified_parts": list(changes)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="mode", required=True)
    read = subs.add_parser("probe", help="read and aggregate Zotero data")
    sources = read.add_mutually_exclusive_group()
    sources.add_argument("--db", type=Path, help="standalone SQLite snapshot")
    sources.add_argument("--api-only", action="store_true")
    read.add_argument("--library", default="/api/users/0", help="local library route")
    read.add_argument("--db-library-id", type=int, default=1, help="numeric SQLite library ID")
    read.add_argument("--collection", help="collection key")
    read.add_argument("--journal", action="append", default=[], help="journal name; repeat to count multiple")
    read.add_argument("--aliases", type=Path, help="JSON journal names mapped to alias/ISSN arrays")
    read.add_argument("--limit", type=int, help="cap sample size; defaults to 1, or all with --journal")
    read.add_argument("--snapshot-dir", type=Path, help="working directory for temporary SQLite copies")
    add = subs.add_parser("ingest", help="preview or create a DOI item using Zotero Connector")
    add.add_argument("--item", required=True, type=Path, help="verified journalArticle metadata in Zotero JSON")
    add.add_argument("--commit", action="store_true", help="authorize one Connector write after DOI deduplication")
    patch = subs.add_parser("transplant", help="transfer refreshed fields to a clean staged DOCX")
    patch.add_argument("original", type=Path)
    patch.add_argument("refreshed", type=Path)
    patch.add_argument("output", type=Path)
    for command in (read, add):
        command.add_argument("--base", default="http://127.0.0.1:23119")
        command.add_argument("--timeout", type=float, default=5)
    for command in (read, add, patch):
        command.add_argument("--json", nargs="?", const="-")
    args = parser.parse_args()
    if args.mode == "probe":
        if args.limit is not None and args.limit < 1:
            parser.error("--limit must be positive")
        if not re.fullmatch(r"/api/(?:users|groups)/\d+", args.library):
            parser.error("--library must be /api/users/<id> or /api/groups/<id>")
    try:
        report({"probe": probe, "ingest": ingest, "transplant": transplant}[args.mode](args), args.json)
        return 0
    except GateError as error:
        print(f"{parser.prog}: {error}", file=sys.stderr)
        return 1
    except Exception as error:
        print(f"{parser.prog}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

