"""Builders for fictitious template files used in tests."""

from __future__ import annotations

from pathlib import Path

import openpyxl
from docx import Document


def make_docx(path: Path, *, split_name: bool = True) -> Path:
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "TEST SHIPPING AGENCY PVT LTD – Ref MV OLD STAR"
    doc.sections[0].footer.paragraphs[0].text = "Page footer – IMO 9999993"
    p = doc.add_paragraph()
    if split_name:
        p.add_run("Vessel Name: MV OLD ")
        p.add_run("STAR").bold = True
    else:
        p.add_run("Vessel Name: MV OLD STAR")
    doc.add_paragraph("IMO No: 9999993")
    doc.add_paragraph("ETA: 12/11/2026")
    doc.add_paragraph("Master signature: ____________")
    t = doc.add_table(rows=2, cols=2)
    t.cell(0, 0).text = "Call Sign"
    t.cell(0, 1).text = "XOLD1"
    t.cell(1, 0).text = "Shipper"
    inner = t.cell(1, 1).add_table(rows=1, cols=1)
    inner.cell(0, 0).text = "Dummy Exporters Ltd"
    doc.save(path)
    return path


def make_xlsx(path: Path) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Arrival"
    ws["A1"] = "Vessel Name"
    ws["B1"] = "MV OLD STAR"
    ws["A2"] = "IMO"
    ws["B2"] = 9999993
    ws["A3"] = "GRT"
    ws["B3"] = "1234.50"
    ws["A4"] = "Total"
    ws["B4"] = "=B3*2"
    ws["A5"] = "ETA"
    ws.merge_cells("C1:D1")
    ws.column_dimensions["E"].hidden = True
    ws2 = wb.create_sheet("Hidden")
    ws2.sheet_state = "hidden"
    ws2["A1"] = "internal"
    wb.save(path)
    return path
