import json
import os
import sqlite3
import stat

import pytest

from shipdocs.domain.catalog import FormatError, Kind, lookup, render
from shipdocs.engine.analysis import analyze
from shipdocs.engine.formats import FormatProblem, identify
from shipdocs.services.records import ConfirmationRequired, RecordError, ValidationFailed
from tests.samples import make_docx, make_xlsx


@pytest.fixture
def docx(tmp_path):
    return make_docx(tmp_path / "Arrival Report.docx")


@pytest.fixture
def xlsx(tmp_path):
    return make_xlsx(tmp_path / "Crew List.xlsx")


def actions(ctx):
    return [r["action"] for r in ctx.db.query("SELECT action FROM audit_logs ORDER BY id")]


# --------------------------------------------------------------- formats
def test_identify_checks_signature(tmp_path, docx):
    assert identify(docx) == "DOCX"
    fake = tmp_path / "fake.docx"
    fake.write_bytes(b"not a zip at all")
    with pytest.raises(FormatProblem, match="signature"):
        identify(fake)
    ole = tmp_path / "locked.docx"
    ole.write_bytes(bytes.fromhex("D0CF11E0A1B11AE1") + b"\0" * 100)
    with pytest.raises(FormatProblem, match="password"):
        identify(ole)
    renamed = tmp_path / "renamed.doc"
    renamed.write_bytes(docx.read_bytes())
    with pytest.raises(FormatProblem, match="renamed"):
        identify(renamed)
    for name, msg in (("x.docm", "Macro"), ("x.txt", "Unsupported")):
        (tmp_path / name).write_bytes(b"PK")
        with pytest.raises(FormatProblem, match=msg):
            identify(tmp_path / name)
    (tmp_path / "empty.pdf").write_bytes(b"")
    with pytest.raises(FormatProblem, match="empty"):
        identify(tmp_path / "empty.pdf")


# --------------------------------------------------------------- catalog
def test_catalog_and_render():
    assert lookup("cargo[2].quantity").cargo_line == 2
    assert lookup("cargo[0].quantity") is None and lookup("vessel.nope") is None and lookup("vessel.notes") is None
    assert render("2026-12-20 06:00", Kind.DATETIME, "DD-MMM-YYYY HH:MM") == "20-Dec-2026 06:00"
    assert render("2026-03-05", Kind.DATE, "DD MMMM YYYY") == "05 March 2026"
    assert render("32456.70", Kind.DECIMAL, None) == "32456.70"
    assert render("mv test", Kind.TEXT, "UPPER") == "MV TEST"
    with pytest.raises(FormatError, match="no time"):
        render("2026-12-20", Kind.DATETIME, "DD/MM/YYYY HH:MM")
    with pytest.raises(FormatError):
        render("32456.70", Kind.DECIMAL, "UPPER")
    with pytest.raises(FormatError, match="empty"):
        render(None, Kind.TEXT, None)


# -------------------------------------------------------------- analysis
def test_docx_analysis_locations_and_candidates(docx):
    a = analyze(docx, "DOCX", [("MV OLD STAR", "vessel.name", "vessel 'MV OLD STAR'")])
    scopes = {i.scope for i in a.items}
    assert {"BODY", "TABLE", "HEADER", "FOOTER"} <= scopes
    assert a.summary["nested_tables"] == 1 and a.summary["split_run_paragraphs"] == 1
    assert len(a.occurrences("MV OLD STAR")) == 2 and len(a.occurrences("MV OLD STAR", "BODY")) == 1
    cands = {c.source_text: c for c in a.candidates}
    assert cands["MV OLD STAR"].split_runs and cands["MV OLD STAR"].suggested_field == "vessel.name"
    assert cands["9999993"].suggested_field == "vessel.imo_number" and cands["9999993"].occurrences == 2
    assert cands["XOLD1"].suggested_field == "vessel.call_sign"
    assert cands["Dummy Exporters Ltd"].suggested_field == "cargo[1].shipper"
    assert not a.blocking


def test_docx_tracked_changes_block(tmp_path, docx):
    import zipfile
    out = tmp_path / "tracked.docx"
    with zipfile.ZipFile(docx) as zin, zipfile.ZipFile(out, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item)
            if item.filename == "word/document.xml":
                data = data.replace(b"<w:t>IMO No: 9999993</w:t>",
                                    b'<w:t>IMO No: 9999993</w:t></w:r><w:del w:id="1" w:author="x"><w:r>'
                                    b"<w:delText>OLD</w:delText></w:r></w:del><w:r><w:t></w:t>")
            zout.writestr(item, data)
    a = analyze(out, "DOCX")
    assert [f.code for f in a.blocking] == ["TRACKED_CHANGES"]
    assert not any("OLD" == i.text for i in a.items)


def test_xlsx_analysis(xlsx):
    a = analyze(xlsx, "XLSX")
    assert a.summary["formula_cells"] == 1 and a.summary["merged_ranges"] == 1 and a.summary["hidden_columns"] == 1
    assert a.sheets["Arrival"]["formula_cells"] == ["B4"]
    assert any(f.code == "HIDDEN_SHEET" for f in a.findings)
    cands = {c.source_text: c for c in a.candidates}
    assert cands["Arrival!B5"].suggested_field == "voyage.eta"
    assert "Arrival!B4" not in cands  # formula cell is never proposed


def test_damaged_file_is_reported_not_skipped(tmp_path):
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"PK\x03\x04garbage")
    a = analyze(bad, "XLSX")
    assert not a.supported and a.blocking[0].code == "ANALYSIS_FAILED"


# ---------------------------------------------------------------- import
def test_import_protects_original(ctx, docx):
    before = docx.read_bytes()
    tid = ctx.templates.import_file(docx, category="Port")
    tpl = ctx.templates.get(tid)
    v = ctx.templates.latest_version(tid)
    stored = ctx.templates.stored_file(v)
    assert tpl["name"] == "Arrival Report" and tpl["file_format"] == "DOCX" and v["version"] == 1
    assert stored.read_bytes() == before and docx.read_bytes() == before
    assert not stored.stat().st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
    assert ctx.templates.verify_version(v) is None
    assert actions(ctx)[-1] == "TEMPLATE_IMPORTED"
    assert list((ctx.paths.template_store / ".incoming").iterdir()) == []


def test_import_duplicate_needs_confirmation_and_bad_file_rejected(ctx, docx, tmp_path):
    ctx.templates.import_file(docx)
    with pytest.raises(ConfirmationRequired) as exc:
        ctx.templates.import_file(docx)
    assert len(exc.value.warnings) == 2
    ctx.templates.import_file(docx, name="Arrival Report (copy)", accept_warnings=True)
    bad = tmp_path / "x.xlsx"
    bad.write_bytes(b"junk")
    with pytest.raises(ValidationFailed, match="signature"):
        ctx.templates.import_file(bad)
    assert len(ctx.templates.list()) == 2


def test_failed_import_leaves_no_file_or_row(ctx, docx, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("audit failure")
    monkeypatch.setattr(ctx.audit, "record", boom)
    with pytest.raises(RuntimeError):
        ctx.templates.import_file(docx)
    assert ctx.db.query("SELECT * FROM templates") == []
    files = [p for p in ctx.paths.template_store.rglob("*") if p.is_file()]
    assert files == []


def test_tampered_original_is_detected(ctx, docx):
    tid = ctx.templates.import_file(docx)
    v = ctx.templates.latest_version(tid)
    path = ctx.templates.stored_file(v)
    os.chmod(path, 0o644)
    path.write_bytes(path.read_bytes() + b"x")
    problems = ctx.templates.verify_all()
    assert len(problems) == 1 and "checksum" in problems[0][1]
    assert actions(ctx)[-1] == "TEMPLATE_INTEGRITY_FAILED"
    assert not ctx.templates.analysis(v["id"]).supported


def test_versions_are_immutable_and_new_version_copies_mappings_unapproved(ctx, docx, tmp_path):
    tid = ctx.templates.import_file(docx)
    v1 = ctx.templates.latest_version(tid)["id"]
    ctx.mappings.create(v1, {"source_text": "XOLD1", "target_field": "vessel.call_sign"})
    ctx.mappings.approve(v1)
    v2_file = make_docx(tmp_path / "Arrival Report v2.docx", split_name=False)
    v2 = ctx.templates.add_version(tid, v2_file, notes="Updated by port")
    assert ctx.templates.latest_version(tid)["version"] == 2
    assert [m["is_approved"] for m in ctx.mappings.list(v2)] == [0]
    assert ctx.mappings.approval_state(v2) == "NOT_APPROVED"
    with pytest.raises(RecordError, match="latest version"):
        ctx.mappings.create(v1, {"source_text": "Shipper", "target_field": "cargo[1].shipper"})
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        with ctx.db.transaction() as conn:
            conn.execute("UPDATE template_versions SET sha256 = ? WHERE id = ?", ("0" * 64, v1))
    with pytest.raises(ValidationFailed, match="same format"):
        ctx.templates.add_version(tid, make_xlsx(tmp_path / "x.xlsx"))


def test_edit_enable_archive(ctx, docx):
    tid = ctx.templates.import_file(docx)
    assert ctx.templates.update(tid, {"name": "Arrival Report – Port", "category": "Port"}) == ["name", "category"]
    ctx.templates.set_enabled(tid, False)
    ctx.templates.set_archived(tid, True)
    assert ctx.templates.list() == [] and len(ctx.templates.list(state="archived")) == 1
    with pytest.raises(RecordError, match="archived"):
        ctx.templates.update(tid, {"name": "x"})
    ctx.templates.set_archived(tid, False)
    assert ctx.dashboard.stats().templates_total == 1 and ctx.dashboard.stats().templates_enabled == 0


# --------------------------------------------------------------- mappings
@pytest.fixture
def docx_version(ctx, docx):
    tid = ctx.templates.import_file(docx)
    return ctx.templates.latest_version(tid)["id"]


def test_mapping_validation(ctx, docx_version):
    v = docx_version
    with pytest.raises(ValidationFailed) as exc:
        ctx.mappings.create(v, {"source_text": "NOT IN DOC", "target_field": "vessel.name"})
    assert "does not occur" in exc.value.errors["source_text"]
    with pytest.raises(ValidationFailed) as exc:
        ctx.mappings.create(v, {"source_text": "XOLD1", "target_field": "vessel.bogus"})
    assert "target_field" in exc.value.errors
    with pytest.raises(ValidationFailed) as exc:
        ctx.mappings.create(v, {"source_text": "12/11/2026", "target_field": "voyage.eta", "format_pattern": "UPPER"})
    assert "format_pattern" in exc.value.errors
    with pytest.raises(ConfirmationRequired, match="occurs 2 times"):
        ctx.mappings.create(v, {"source_text": "MV OLD STAR", "target_field": "vessel.name"})
    mid = ctx.mappings.create(v, {"source_text": "MV OLD STAR", "target_field": "vessel.name",
                                  "location_scope": "BODY"})
    assert ctx.mappings.get(mid)["expected_occurrences"] == 1
    with pytest.raises(ValidationFailed, match="already used"):
        ctx.mappings.create(v, {"source_text": "MV OLD STAR", "target_field": "vessel.name"},
                            accept_warnings=True)
    nth = ctx.mappings.create(v, {"source_text": "9999993", "target_field": "vessel.imo_number",
                                  "replacement_rule": "NTH", "occurrence": 2})
    assert json.loads(ctx.mappings.get(nth)["rule_options_json"]) == {"occurrence": 2}
    with pytest.raises(ValidationFailed) as exc:
        ctx.mappings.create(v, {"source_text": "9999993", "target_field": "vessel.imo_number",
                                "replacement_rule": "NTH", "occurrence": 3})
    assert "occurrence" in exc.value.errors
    with pytest.raises(ValidationFailed, match="overlaps with protected"):
        ctx.mappings.create(v, {"source_text": "Master signature", "is_protected": True})
        ctx.mappings.create(v, {"source_text": "Master", "target_field": "voyage.master_name"})


def test_xlsx_cell_mappings(ctx, xlsx):
    tid = ctx.templates.import_file(xlsx)
    v = ctx.templates.latest_version(tid)["id"]
    with pytest.raises(ValidationFailed, match="formula"):
        ctx.mappings.create(v, {"source_text": "Arrival!B4", "target_field": "vessel.grt"})
    with pytest.raises(ValidationFailed, match="merged"):
        ctx.mappings.create(v, {"source_text": "Arrival!D1", "target_field": "vessel.name"})
    with pytest.raises(ValidationFailed, match="does not exist"):
        ctx.mappings.create(v, {"source_text": "Nope!A1", "target_field": "vessel.name"})
    mid = ctx.mappings.create(v, {"source_text": "Arrival!B5", "target_field": "voyage.eta",
                                  "format_pattern": "DD/MM/YYYY HH:MM"})
    row = ctx.mappings.get(mid)
    assert row["replacement_rule"] == "CELL" and row["location_scope"] == "Arrival!B5"
    with pytest.raises(ValidationFailed, match="already mapped"):
        ctx.mappings.create(v, {"source_text": "Arrival!B5", "target_field": "voyage.etb"})


def test_approval_is_bound_to_exact_mapping_set(ctx, docx_version):
    v = docx_version
    with pytest.raises(RecordError, match="no replacement mappings"):
        ctx.mappings.approve(v)
    m1 = ctx.mappings.create(v, {"source_text": "XOLD1", "target_field": "vessel.call_sign"})
    ctx.mappings.approve(v, "Checked against port sample")
    assert ctx.mappings.approval_state(v) == "APPROVED"
    row = ctx.templates.list()[0]
    assert ctx.templates.status(row, ctx.mappings).code == "READY"
    ctx.mappings.update(m1, {"format_pattern": "UPPER"})
    assert ctx.mappings.approval_state(v) == "NOT_APPROVED"
    assert ctx.mappings.decisions(v)[0]["decision"] == "REVOKED"
    assert ctx.templates.status(ctx.templates.list()[0], ctx.mappings).code == "NOT_APPROVED"
    ctx.mappings.approve(v)
    with pytest.raises(ValidationFailed):
        ctx.mappings.revoke(v, " ")
    ctx.mappings.revoke(v, "Port changed the form")
    assert ctx.mappings.approval_state(v) == "NOT_APPROVED"
    ctx.mappings.approve(v)
    # a raw edit behind the application's back invalidates approval
    with ctx.db.transaction() as conn:
        conn.execute("UPDATE template_mappings SET target_field = 'vessel.flag' WHERE id = ?", (m1,))
    assert ctx.mappings.approval_state(v) == "STALE"
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        with ctx.db.transaction() as conn:
            conn.execute("DELETE FROM mapping_approvals")
    assert {"MAPPINGS_APPROVED", "MAPPINGS_REVOKED", "MAPPING_MODIFIED"} <= set(actions(ctx))


def test_approval_blocked_by_tampering_and_protected_templates(ctx, docx_version, docx):
    v = docx_version
    ctx.mappings.create(v, {"source_text": "XOLD1", "target_field": "vessel.call_sign"})
    path = ctx.templates.stored_file(ctx.templates.version(v))
    os.chmod(path, 0o644)
    path.write_bytes(path.read_bytes() + b"x")
    with pytest.raises(RecordError, match="checksum"):
        ctx.mappings.approve(v)
    tid = ctx.templates.import_file(docx, name="Licence", protection_level="PROTECTED_OFFICIAL",
                                    accept_warnings=True)
    pv = ctx.templates.latest_version(tid)["id"]
    with pytest.raises(RecordError, match="protected official"):
        ctx.mappings.create(pv, {"source_text": "XOLD1", "target_field": "vessel.call_sign"})
    assert ctx.templates.status(ctx.templates.list("Licence")[0], ctx.mappings).code == "PROTECTED"


def test_remove_mapping_is_audited(ctx, docx_version):
    mid = ctx.mappings.create(docx_version, {"source_text": "XOLD1", "target_field": "vessel.call_sign"})
    ctx.mappings.remove(mid)
    assert ctx.mappings.list(docx_version) == []
    entry = json.loads(ctx.audit.recent(1)[0]["details_json"])
    assert entry["mapping"]["source_text"] == "XOLD1"
    assert ctx.audit.verify_chain().ok
