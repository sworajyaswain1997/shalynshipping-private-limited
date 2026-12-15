"""Read-only structural analysis of template files.

The analysis lists every piece of text with its location, reports structures that need
attention (BLOCKING ones prevent mapping approval), and proposes *candidate* fields. Candidates
are suggestions only: nothing is mapped until a person creates and approves a mapping.
The analysed file is opened read-only and never modified.
"""

from __future__ import annotations

import re
import warnings
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from lxml import etree

from shipdocs.domain.fields import imo_checksum_ok

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
NS = {"w": W, "mc": MC}
ANALYZER_VERSION = 1

WORD_SCOPES = ("ANY", "BODY", "TABLE", "HEADER", "FOOTER", "TEXTBOX", "FOOTNOTE")
INFO, WARNING, BLOCKING = "INFO", "WARNING", "BLOCKING"


@dataclass
class TextItem:
    location: str
    scope: str
    text: str
    runs: int = 1
    kind: str = "text"          # text | number | date | formula (spreadsheets)


@dataclass
class Finding:
    severity: str
    code: str
    message: str
    location: str = ""


@dataclass
class Candidate:
    source_text: str
    suggested_field: str | None
    reason: str
    scope: str = "ANY"
    occurrences: int = 0
    locations: list[str] = field(default_factory=list)
    split_runs: bool = False


@dataclass
class Analysis:
    file_format: str
    supported: bool
    summary: dict[str, object] = field(default_factory=dict)
    items: list[TextItem] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    candidates: list[Candidate] = field(default_factory=list)
    sheets: dict[str, dict] = field(default_factory=dict)

    @property
    def blocking(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == BLOCKING]

    def add(self, severity: str, code: str, message: str, location: str = "") -> None:
        self.findings.append(Finding(severity, code, message, location))

    # -------------------------------------------------------------- counting
    def items_in_scope(self, scope: str) -> list[TextItem]:
        scope = scope or "ANY"
        if scope == "ANY":
            return self.items
        if self.file_format in ("XLSX", "XLS"):
            if "!" in scope:
                return [i for i in self.items if i.location == scope]
            return [i for i in self.items if i.location.split("!", 1)[0] == scope]
        return [i for i in self.items if i.scope == scope]

    def occurrences(self, text: str, scope: str = "ANY") -> list[tuple[TextItem, int]]:
        """Every (item, start offset) where ``text`` occurs (case-sensitive, non-overlapping)."""
        out = []
        if not text:
            return out
        for item in self.items_in_scope(scope):
            start = item.text.find(text)
            while start != -1:
                out.append((item, start))
                start = item.text.find(text, start + len(text))
        return out


# ====================================================================== entry
def analyze(path: Path, file_format: str, known_values: list[tuple[str, str, str]] | None = None) -> Analysis:
    """``known_values`` are (value, field key, description) from existing records, used only
    to suggest candidates (e.g. an old vessel name left in a previously filled document)."""
    fmt = file_format.upper()
    try:
        if fmt == "DOCX":
            a = _analyze_docx(path)
        elif fmt == "XLSX":
            a = _analyze_xlsx(path)
        elif fmt == "XLS":
            a = _analyze_xls(path)
        elif fmt == "PDF":
            a = _analyze_pdf(path)
        else:
            a = Analysis(fmt, False)
            a.add(BLOCKING, "LEGACY_DOC", "Legacy Word (.doc) files cannot be analysed directly. They will be "
                  "analysed on a converted working copy once LibreOffice conversion is available (Milestone 5).")
    except Exception as exc:  # a damaged file must be reported, never silently skipped
        a = Analysis(fmt, False)
        a.add(BLOCKING, "ANALYSIS_FAILED", f"The file could not be analysed: {type(exc).__name__}: {exc}")
    if a.supported:
        _find_candidates(a, known_values or [])
    a.summary["text_items"] = len(a.items)
    a.summary["blocking_findings"] = len(a.blocking)
    return a


# ======================================================================= DOCX
_PART_RE = re.compile(r"^word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml$")


def _part_scope(part: str) -> str:
    name = part[5:-4]
    if name.startswith("header"):
        return "HEADER"
    if name.startswith("footer"):
        return "FOOTER"
    if name in ("footnotes", "endnotes"):
        return "FOOTNOTE"
    return "BODY"


def _own_runs(p):
    """Runs belonging to paragraph ``p`` itself (not to a text-box paragraph nested inside it),
    excluding deleted text."""
    for r in p.iter(f"{{{W}}}r"):
        if next(r.iterancestors(f"{{{W}}}p")) is not p:
            continue
        if any(x.tag in (f"{{{W}}}del", f"{{{W}}}moveFrom") for x in r.iterancestors()):
            continue
        yield r


def _paragraph_text(p) -> tuple[str, int]:
    parts, runs = [], 0
    for r in _own_runs(p):
        has_text = False
        for child in r:
            if child.tag == f"{{{W}}}t" and child.text:
                parts.append(child.text)
                has_text = True
            elif child.tag == f"{{{W}}}tab":
                parts.append("\t")
            elif child.tag in (f"{{{W}}}br", f"{{{W}}}cr"):
                parts.append("\n")
        runs += has_text
    return "".join(parts), runs


def _analyze_docx(path: Path) -> Analysis:
    a = Analysis("DOCX", True)
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        parts = sorted(n for n in names if _PART_RE.match(n))
        parts.sort(key=lambda n: (0 if n == "word/document.xml" else 1, n))
        counts: Counter = Counter()
        for part in parts:
            root = etree.fromstring(zf.read(part))
            base_scope = _part_scope(part)
            label = part[5:-4]
            tables = {t: i for i, t in enumerate(root.iter(f"{{{W}}}tbl"), 1)}
            para_no = 0
            for p in root.iter(f"{{{W}}}p"):
                ancestors = list(p.iterancestors())
                if any(x.tag == f"{{{MC}}}Fallback" for x in ancestors):
                    continue  # duplicate legacy rendering of an mc:Choice text box
                text, runs = _paragraph_text(p)
                para_no += 1
                if not text.strip():
                    continue
                if any(x.tag == f"{{{W}}}txbxContent" for x in ancestors):
                    scope = "TEXTBOX"
                elif base_scope == "BODY" and any(x.tag == f"{{{W}}}tbl" for x in ancestors):
                    scope = "TABLE"
                else:
                    scope = base_scope
                loc = _docx_location(label, p, ancestors, tables, para_no)
                a.items.append(TextItem(loc, scope, text, runs))
            counts["tables"] += len(tables)
            counts["nested_tables"] += sum(1 for t in tables if any(x.tag == f"{{{W}}}tbl" for x in t.iterancestors()))
            counts["images"] += len(root.findall(f".//{{{W}}}drawing")) + len(root.findall(f".//{{{W}}}pict"))
            _docx_findings(a, root, label)
            if part == "word/document.xml":
                counts["sections"] = len(root.findall(f".//{{{W}}}sectPr"))
        a.summary.update(counts)
        a.summary["headers"] = sum(1 for n in parts if "/header" in n)
        a.summary["footers"] = sum(1 for n in parts if "/footer" in n)
        a.summary["paragraphs_with_text"] = len(a.items)
        a.summary["split_run_paragraphs"] = sum(1 for i in a.items if i.runs > 1)
        if any(n.startswith("word/_xmlsignatures/") or n.startswith("_xmlsignatures/") for n in names):
            a.add(BLOCKING, "DIGITAL_SIGNATURE", "The document is digitally signed. Changing it would invalidate "
                  "the signature, so it must be treated as a protected official document.")
        if any(n.startswith("word/embeddings/") for n in names):
            a.add(WARNING, "EMBEDDED_OBJECTS", "The document contains embedded objects (e.g. Excel sheets). Their "
                  "content is not analysed or changed.")
        if "word/comments.xml" in names:
            a.add(WARNING, "COMMENTS", "The document contains comments. Remove them before use as a template.")
        if "word/settings.xml" in names:
            settings = etree.fromstring(zf.read("word/settings.xml"))
            prot = settings.find(f"{{{W}}}documentProtection")
            if prot is not None and prot.get(f"{{{W}}}enforcement") in ("1", "true", "on"):
                a.add(WARNING, "EDIT_RESTRICTION", "Word editing restrictions are switched on in this document.")
    return a


def _docx_location(label, p, ancestors, tables, para_no) -> str:
    cells = [x for x in ancestors if x.tag == f"{{{W}}}tc"]
    if not cells:
        return f"{label} › paragraph {para_no}"
    bits = []
    for tc in reversed(cells):  # outermost first
        tr = tc.getparent()
        tbl = next(tc.iterancestors(f"{{{W}}}tbl"))
        row = [x for x in tbl if x.tag == f"{{{W}}}tr"].index(tr) + 1 if tr.tag == f"{{{W}}}tr" else "?"
        col = [x for x in tr if x.tag == f"{{{W}}}tc"].index(tc) + 1
        bits.append(f"table {tables.get(tbl, '?')} row {row} cell {col}")
    return f"{label} › " + " › ".join(bits) + f" › paragraph {para_no}"


def _docx_findings(a: Analysis, root, label: str) -> None:
    def count(xpath):
        return len(root.xpath(xpath, namespaces=NS))

    if n := count(".//w:ins | .//w:del | .//w:moveFrom | .//w:moveTo"):
        a.add(BLOCKING, "TRACKED_CHANGES", f"{n} tracked change(s). Accept or reject all changes in Word before "
              "using this file as a template.", label)
    if n := count(".//w:altChunk"):
        a.add(BLOCKING, "ALT_CHUNK", f"{n} embedded foreign document part(s) (altChunk) cannot be verified.", label)
    if n := count(".//w:fldSimple | .//w:instrText"):
        a.add(WARNING, "FIELDS", f"{n} Word field(s) (e.g. dates, page numbers, MERGEFIELD). Word may update their "
              "displayed values when the file is opened; text inside fields will not be replaced.", label)
    if n := count(".//w:sdt"):
        a.add(INFO, "CONTENT_CONTROLS", f"{n} content control(s).", label)
    if n := count(".//mc:AlternateContent"):
        a.add(INFO, "ALTERNATE_CONTENT", f"{n} shape(s) / text box(es) stored with a compatibility copy; both "
              "copies must be updated identically during generation.", label)
    if n := count(".//w:object"):
        a.add(WARNING, "OLE_OBJECTS", f"{n} embedded OLE object(s); their content is not processed.", label)


# ======================================================================= XLSX
def _cell_text(value) -> tuple[str, str]:
    if isinstance(value, bool):
        return str(value).upper(), "number"
    if isinstance(value, datetime):
        return (value.strftime("%Y-%m-%d") if value.time() == datetime.min.time()
                else value.strftime("%Y-%m-%d %H:%M")), "date"
    if isinstance(value, date):
        return value.isoformat(), "date"
    if isinstance(value, float) and value.is_integer():
        return str(int(value)), "number"
    if isinstance(value, (int, float)):
        return repr(value), "number"
    return str(value), "text"


def _analyze_xlsx(path: Path) -> Analysis:
    import openpyxl

    a = Analysis("XLSX", True)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        wb = openpyxl.load_workbook(path, read_only=False, data_only=False, keep_links=True)
    try:
        formulas = 0
        for ws in wb.worksheets:
            info = {"state": ws.sheet_state, "dimension": ws.dimensions,
                    "merged": [str(r) for r in ws.merged_cells.ranges], "formula_cells": [],
                    "print_area": ws.print_area, "validations": len(ws.data_validations.dataValidation),
                    "hidden_rows": sum(1 for d in ws.row_dimensions.values() if d.hidden),
                    "hidden_columns": sum(1 for d in ws.column_dimensions.values() if d.hidden),
                    "images": len(getattr(ws, "_images", [])), "charts": len(getattr(ws, "_charts", [])),
                    "protected": bool(ws.protection.sheet)}
            for row in ws.iter_rows():
                for c in row:
                    if c.value is None or (isinstance(c.value, str) and not c.value.strip()):
                        continue
                    loc = f"{ws.title}!{c.coordinate}"
                    if c.data_type == "f" or (isinstance(c.value, str) and c.value.startswith("=")):
                        info["formula_cells"].append(c.coordinate)
                        formulas += 1
                        a.items.append(TextItem(loc, "CELL", str(c.value), kind="formula"))
                        continue
                    text, kind = _cell_text(c.value)
                    a.items.append(TextItem(loc, "CELL", text, kind=kind))
            a.sheets[ws.title] = info
            if ws.sheet_state != "visible":
                a.add(INFO, "HIDDEN_SHEET", f"Sheet '{ws.title}' is {ws.sheet_state}.", ws.title)
        for cs in wb.chartsheets:
            a.add(INFO, "CHART_SHEET", f"Chart sheet '{cs.title}' (not analysed).", cs.title)
        a.summary.update({
            "sheets": len(wb.worksheets), "formula_cells": formulas,
            "merged_ranges": sum(len(s["merged"]) for s in a.sheets.values()),
            "data_validations": sum(s["validations"] for s in a.sheets.values()),
            "hidden_rows": sum(s["hidden_rows"] for s in a.sheets.values()),
            "hidden_columns": sum(s["hidden_columns"] for s in a.sheets.values()),
            "images": sum(s["images"] for s in a.sheets.values()),
            "charts": sum(s["charts"] for s in a.sheets.values()),
            "defined_names": len(list(wb.defined_names)),
        })
        if getattr(wb, "_external_links", None):
            a.add(WARNING, "EXTERNAL_LINKS", f"{len(wb._external_links)} link(s) to other workbooks. Linked values "
                  "can change when the file is opened elsewhere.")
        if wb.security is not None and (wb.security.lockStructure or wb.security.workbookPassword):
            a.add(INFO, "WORKBOOK_PROTECTION", "The workbook structure is protected.")
    finally:
        wb.close()
    for w in caught:
        a.add(INFO, "READER_NOTE", f"The analysis reader ignored an unsupported feature: {w.message}. "
              "The original file is not modified.")
    return a


# ======================================================================== XLS
def _analyze_xls(path: Path) -> Analysis:
    import xlrd

    a = Analysis("XLS", True)
    book = xlrd.open_workbook(str(path), on_demand=True)
    try:
        for sh in book.sheets():
            info = {"state": "visible" if sh.visibility == 0 else "hidden", "dimension": f"{sh.nrows}x{sh.ncols}",
                    "merged": [], "formula_cells": [], "print_area": None, "validations": 0}
            for r in range(sh.nrows):
                for c in range(sh.ncols):
                    cell = sh.cell(r, c)
                    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                        continue
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        value = xlrd.xldate_as_datetime(cell.value, book.datemode)
                    else:
                        value = cell.value
                    if isinstance(value, str) and not value.strip():
                        continue
                    text, kind = _cell_text(value)
                    a.items.append(TextItem(f"{sh.name}!{xlrd.formula.cellname(r, c)}", "CELL", text, kind=kind))
            a.sheets[sh.name] = info
        a.summary["sheets"] = book.nsheets
    finally:
        book.release_resources()
    a.add(INFO, "LEGACY_XLS", "Legacy .xls: generation will use a LibreOffice working copy (Milestone 5). Formulas "
          "are shown with their last calculated values by this reader.")
    return a


# ======================================================================== PDF
def _analyze_pdf(path: Path) -> Analysis:
    import fitz

    a = Analysis("PDF", True)
    doc = fitz.open(path)
    try:
        if doc.needs_pass:
            a.supported = False
            a.add(BLOCKING, "PDF_ENCRYPTED", "The PDF is password-protected and cannot be analysed.")
            return a
        text_pages, images, widgets, signatures = 0, 0, 0, 0
        for page in doc:
            blocks = page.get_text("blocks")
            if any(b[4].strip() for b in blocks):
                text_pages += 1
            for b_no, b in enumerate(blocks, 1):
                if b[6] == 0 and b[4].strip():
                    a.items.append(TextItem(f"page {page.number + 1} › block {b_no}", "PAGE", b[4].strip()))
            images += len(page.get_images(full=True))
            for wdg in page.widgets() or []:
                widgets += 1
                if wdg.field_type == fitz.PDF_WIDGET_TYPE_SIGNATURE:
                    signatures += 1
        a.summary.update({"pages": doc.page_count, "pages_with_text": text_pages, "images": images,
                          "form_fields": widgets, "signature_fields": signatures})
        if signatures:
            a.add(BLOCKING, "PDF_SIGNATURE_FIELD", f"{signatures} signature field(s). Signed documents are never "
                  "modified automatically.")
        if text_pages < doc.page_count:
            a.add(WARNING, "PDF_NO_TEXT", f"{doc.page_count - text_pages} page(s) have no text layer (likely scanned).")
        a.add(INFO, "PDF_PENDING", "PDF classification (editable / scanned / signed / stamped / reference-only) "
              "arrives in Milestone 5. PDFs cannot be mapped before then.")
    finally:
        doc.close()
    return a


# ================================================================= candidates
LABELS: list[tuple[str, str]] = [
    ("name of vessel", "vessel.name"), ("vessel name", "vessel.name"), ("name of ship", "vessel.name"),
    ("ship's name", "vessel.name"), ("ships name", "vessel.name"), ("vessel", "vessel.name"),
    ("previous name", "vessel.previous_name"), ("imo number", "vessel.imo_number"), ("imo no", "vessel.imo_number"),
    ("imo", "vessel.imo_number"), ("mmsi", "vessel.mmsi_number"), ("call sign", "vessel.call_sign"),
    ("callsign", "vessel.call_sign"), ("flag", "vessel.flag"), ("type of vessel", "vessel.vessel_type"),
    ("vessel type", "vessel.vessel_type"), ("gross tonnage", "vessel.grt"), ("grt", "vessel.grt"),
    ("net tonnage", "vessel.nrt"), ("nrt", "vessel.nrt"), ("deadweight", "vessel.dwt"), ("dwt", "vessel.dwt"),
    ("length overall", "vessel.loa"), ("loa", "vessel.loa"), ("beam", "vessel.beam"), ("breadth", "vessel.beam"),
    ("summer draft", "vessel.summer_draft"), ("max draft", "vessel.max_draft"), ("owner", "vessel.registered_owner"),
    ("registered owner", "vessel.registered_owner"), ("technical manager", "vessel.technical_manager"),
    ("master", "voyage.master_name"), ("name of master", "voyage.master_name"), ("captain", "voyage.master_name"),
    ("rotation no", "voyage.rotation_number"), ("rotation number", "voyage.rotation_number"),
    ("rotation", "voyage.rotation_number"), ("rotation date", "voyage.rotation_date"), ("eta", "voyage.eta"),
    ("etb", "voyage.etb"), ("etd", "voyage.etd"), ("last port", "voyage.last_port_of_call"),
    ("last port of call", "voyage.last_port_of_call"), ("previous port", "voyage.previous_port"),
    ("next port", "voyage.next_port"), ("port of arrival", "voyage.arrival_port"),
    ("arrival port", "voyage.arrival_port"), ("port of departure", "voyage.departure_port"),
    ("date of arrival", "voyage.arrival_date"), ("arrival date", "voyage.arrival_date"),
    ("date of departure", "voyage.departure_date"), ("departure date", "voyage.departure_date"),
    ("shipper", "cargo[1].shipper"), ("consignee", "cargo[1].consignee"), ("notify party", "cargo[1].notify_party"),
    ("description of cargo", "cargo[1].description"), ("cargo", "cargo[1].description"),
    ("quantity", "cargo[1].quantity"), ("port of loading", "cargo[1].loading_port"),
    ("port of discharge", "cargo[1].discharging_port"), ("agent", "agency.name"), ("agents", "agency.name"),
    ("gstin", "agency.gst_number"), ("gst no", "agency.gst_number"), ("cin", "agency.cin_number"),
]
_LABEL_MAP = dict(LABELS)
_LABEL_VALUE_RE = re.compile(r"^\s*([A-Za-z][A-Za-z.'/ ]{1,40}?)\s*[:\-–]\s*(\S[^\t\n]*?)\s*$")
_PLACEHOLDER_RE = re.compile(r"\{\{[^{}]{1,60}\}\}|<<[^<>]{1,60}>>|«[^«»]{1,60}»|\[[A-Z][A-Z0-9 _./-]{2,40}\]")
_BLANK_RE = re.compile(r"_{4,}|\.{6,}")
_IMO_RE = re.compile(r"\bIMO(?:\s*(?:No\.?|Number|#))?\s*[:.]?\s*(\d{7})\b", re.IGNORECASE)
_MMSI_RE = re.compile(r"\bMMSI(?:\s*(?:No\.?|Number|#))?\s*[:.]?\s*(\d{9})\b", re.IGNORECASE)
_DATE_RE = re.compile(r"\b(\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}[ -](?:Jan|Feb|Mar|Apr|May|Jun|"
                      r"Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*[ -]\d{2,4})\b")


def _norm_label(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z' ]", " ", text.lower())).strip().rstrip("'")


def label_field(text: str) -> str | None:
    return _LABEL_MAP.get(_norm_label(text))


def _find_candidates(a: Analysis, known: list[tuple[str, str, str]]) -> None:
    found: dict[tuple[str, str], Candidate] = {}

    def add(text: str, fld: str | None, reason: str, scope: str = "ANY") -> None:
        text = text.strip(" \t")
        if not text or (text, scope) in found:
            return
        occ = a.occurrences(text, scope)
        if not occ:
            return
        found[(text, scope)] = Candidate(text, fld, reason, scope, len(occ),
                                         sorted({i.location for i, _ in occ})[:20],
                                         any(i.runs > 1 for i, _ in occ))

    texts = [i for i in a.items if i.kind != "formula"]
    for value, fld, desc in known:
        if len(value) >= 3 and any(re.search(rf"(?<!\w){re.escape(value)}(?!\w)", i.text) for i in texts):
            add(value, fld, f"Matches {desc} already in the database")
    for i in texts:
        for m in _IMO_RE.finditer(i.text):
            ok = imo_checksum_ok(m.group(1))
            add(m.group(1), "vessel.imo_number" if ok else None,
                "IMO number" + ("" if ok else " (fails the check digit – verify before mapping)"))
        for m in _MMSI_RE.finditer(i.text):
            add(m.group(1), "vessel.mmsi_number", "MMSI number")
        for m in _PLACEHOLDER_RE.finditer(i.text):
            add(m.group(0), label_field(m.group(0).strip("{}<>«»[]").replace("_", " ")), "Placeholder")
        m = _LABEL_VALUE_RE.match(i.text)
        if m and (fld := label_field(m.group(1))) and not _BLANK_RE.fullmatch(m.group(2)):
            add(m.group(2), fld, f"Value after the label '{m.group(1).strip()}'")
        for m in _DATE_RE.finditer(i.text):
            add(m.group(1), None, "Date – choose which date field it is")
    if a.file_format in ("XLSX", "XLS"):
        _sheet_label_candidates(a, found)
    elif a.file_format == "DOCX":
        _table_label_candidates(a, add)
    a.candidates = sorted(found.values(), key=lambda c: (c.suggested_field is None, c.reason, c.source_text))


_CELL_RE = re.compile(r"^(.*cell )(\d+)( › paragraph \d+)$")


def _table_label_candidates(a: Analysis, add) -> None:
    """In Word tables, a label cell followed by a value cell in the same row."""
    by_cell: dict[str, list[TextItem]] = {}
    for i in a.items:
        if m := _CELL_RE.match(i.location):
            by_cell.setdefault(m.group(1) + m.group(2), []).append(i)
    for i in a.items:
        m = _CELL_RE.match(i.location)
        if not m or not (fld := label_field(i.text.rstrip(":"))):
            continue
        prefix = m.group(1) + str(int(m.group(2)) + 1)
        values = [v for k, items in by_cell.items() if k == prefix or k.startswith(prefix + " ›") for v in items]
        if len(values) == 1 and not _BLANK_RE.fullmatch(values[0].text.strip()):
            add(values[0].text, fld, f"Table cell next to the label '{i.text.strip()}'")


def _sheet_label_candidates(a: Analysis, found: dict) -> None:
    from openpyxl.utils.cell import column_index_from_string, coordinate_from_string, get_column_letter

    cells = {i.location: i for i in a.items}
    for item in a.items:
        if item.kind != "text" or not (fld := label_field(item.text.rstrip(":"))):
            continue
        sheet, coord = item.location.split("!", 1)
        col, row = coordinate_from_string(coord)
        right = f"{sheet}!{get_column_letter(column_index_from_string(col) + 1)}{row}"
        neighbour = cells.get(right)
        if neighbour and neighbour.kind == "formula":
            continue
        key = (right, right)
        if key not in found:
            found[key] = Candidate(right, fld, f"Cell to the right of the label '{item.text.strip()}'"
                                   + (f" (currently '{neighbour.text}')" if neighbour else " (currently empty)"),
                                   right, 1, [right])
