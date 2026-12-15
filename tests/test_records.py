import json
import sqlite3

import pytest

from shipdocs.db import Database
from shipdocs.db.migrations import MIGRATIONS
from shipdocs.domain.fields import VESSEL_FIELDS, VOYAGE_FIELDS, imo_checksum_ok, normalize
from shipdocs.services.records import ConfirmationRequired, RecordError, ValidationFailed
from shipdocs.timeutil import utc_now

VESSEL = {"name": "MV TEST OCEAN", "imo_number": "9999993", "mmsi_number": "999000001",
          "call_sign": "XTST1", "flag": "Testland", "grt": "32456.70"}


def audit_actions(ctx):
    return [r["action"] for r in ctx.db.query("SELECT action FROM audit_logs ORDER BY id")]


@pytest.mark.parametrize("imo,ok", [("9074729", True), ("9999993", True), ("9999981", True),
                                    ("9074728", False), ("9999990", False), ("907472", False),
                                    ("90747290", False), ("90747a9", False)])
def test_imo_checksum(imo, ok):
    assert imo_checksum_ok(imo) is ok


def test_field_normalization_never_rewrites_values():
    spec = {f.name: f for f in VESSEL_FIELDS}
    assert normalize(spec["grt"], " 32456.70 ") == ("32456.70", None)
    assert normalize(spec["grt"], "32,456.70")[1]
    assert normalize(spec["grt"], "32456.70 MT")[1]
    assert normalize(spec["name"], "  ")[1] == "Vessel name is required."
    assert normalize(spec["call_sign"], "") == (None, None)
    assert "check-digit" in normalize(spec["imo_number"], "9999990")[1]
    assert "7 digits" in normalize(spec["imo_number"], "IMO 9999993")[1]
    assert normalize(spec["mmsi_number"], "99900001")[1]
    eta = next(f for f in VOYAGE_FIELDS if f.name == "eta")
    rot = next(f for f in VOYAGE_FIELDS if f.name == "rotation_date")
    for bad in ("2026-1-2", "2026-01-2 06:00", "2026-01-02 6:00", "2026-02-30"):
        assert normalize(eta, bad)[1], bad
    assert normalize(rot, "2026-1-2")[1]
    assert normalize(eta, "2026-01-02 06:00") == ("2026-01-02 06:00", None)


def test_vessel_create_records_revision_and_audit(ctx):
    vid = ctx.vessels.create(VESSEL)
    row = ctx.vessels.get(vid)
    assert row["grt"] == "32456.70" and row["imo_number"] == "9999993" and row["nrt"] is None
    assert audit_actions(ctx)[-1] == "VESSEL_CREATED"
    hist = ctx.vessels.history(vid)
    assert len(hist) == 1 and hist[0]["snapshot"]["name"] == "MV TEST OCEAN"
    assert ctx.audit.verify_chain().ok


def test_vessel_validation_errors_are_all_reported(ctx):
    with pytest.raises(ValidationFailed) as exc:
        ctx.vessels.create({"name": "", "imo_number": "9999990", "dwt": "1,000"})
    assert set(exc.value.errors) == {"name", "imo_number", "dwt"}
    assert ctx.vessels.list(state="all") == []


def test_duplicate_imo_is_rejected_and_similar_records_need_confirmation(ctx):
    ctx.vessels.create(VESSEL)
    with pytest.raises(ValidationFailed) as exc:
        ctx.vessels.create({**VESSEL, "name": "OTHER"})
    assert "already used" in exc.value.errors["imo_number"]
    other = {"name": " mv  test ocean ", "imo_number": "9999981", "call_sign": "xtst1"}
    with pytest.raises(ConfirmationRequired) as conf:
        ctx.vessels.create(other)
    assert len(conf.value.warnings) == 2
    vid = ctx.vessels.create(other, accept_warnings=True)
    details = json.loads(ctx.audit.recent(1)[0]["details_json"])
    assert ctx.vessels.get(vid)["name"] == "mv  test ocean"
    assert len(details["accepted_warnings"]) == 2


def test_missing_imo_requires_confirmation(ctx):
    with pytest.raises(ConfirmationRequired, match="No IMO number"):
        ctx.vessels.create({"name": "MV NO IMO"})


def test_vessel_update_diff_history_and_noop(ctx):
    vid = ctx.vessels.create(VESSEL)
    assert ctx.vessels.update(vid, {"grt": "32456.70"}) == []
    assert ctx.vessels.update(vid, {"grt": "32456.700", "nrt": "18000"}) == ["grt", "nrt"]
    hist = ctx.vessels.history(vid)
    assert hist[-1]["changes"]["GRT"] == {"old": "32456.70", "new": "32456.700"}
    entry = json.loads(ctx.audit.recent(1)[0]["details_json"])
    assert entry["changes"]["nrt"] == {"old": None, "new": "18000"}
    with pytest.raises(RecordError, match="Unknown field"):
        ctx.vessels.update(vid, {"is_archived": 1})


def test_archive_restore_and_edit_lock(ctx):
    vid = ctx.vessels.create(VESSEL)
    ctx.vessels.set_active(vid, False)
    assert ctx.vessels.list() == [] and len(ctx.vessels.list(state="inactive")) == 1
    assert ctx.dashboard.stats().vessels == 0
    with pytest.raises(RecordError, match="archived"):
        ctx.vessels.update(vid, {"flag": "Elsewhere"})
    with pytest.raises(ValidationFailed, match="archived"):
        ctx.voyages.create({"vessel_id": vid, "rotation_number": "R1"})
    ctx.vessels.set_active(vid, True)
    assert ctx.vessels.update(vid, {"flag": "Elsewhere"}) == ["flag"]
    assert audit_actions(ctx)[-3:] == ["VESSEL_ARCHIVED", "VESSEL_RESTORED", "VESSEL_MODIFIED"]
    with pytest.raises(sqlite3.IntegrityError):
        with ctx.db.transaction() as conn:
            conn.execute("DELETE FROM vessels WHERE id = ?", (vid,))  # revisions reference it


def test_search_escapes_wildcards(ctx):
    ctx.vessels.create(VESSEL)
    ctx.vessels.create({"name": "MV 100%_SAFE", "imo_number": "9999981"})
    assert [r["name"] for r in ctx.vessels.list("%_")] == ["MV 100%_SAFE"]
    assert [r["name"] for r in ctx.vessels.list("xtst")] == ["MV TEST OCEAN"]


@pytest.fixture
def vessel_id(ctx):
    return ctx.vessels.create(VESSEL)


def test_voyage_rules(ctx, vessel_id):
    base = {"vessel_id": vessel_id, "rotation_number": "R-001", "eta": "2026-12-20 06:00",
            "etb": "2026-12-20 14:30", "etd": "2026-12-22 18:00", "arrival_port": "Test Port"}
    vid = ctx.voyages.create(base)
    row = ctx.voyages.get(vid)
    assert row["status"] == "DRAFT" and row["etb"] == "2026-12-20 14:30"
    with pytest.raises(ValidationFailed) as exc:
        ctx.voyages.create(base)
    assert "already exists" in exc.value.errors["rotation_number"]
    with pytest.raises(ValidationFailed) as exc:
        ctx.voyages.create({**base, "rotation_number": "R-002", "arrival_date": "2026-12-21 10:00",
                            "departure_date": "2026-12-21 09:00", "eta": "20/12/2026"})
    assert set(exc.value.errors) == {"eta"}
    with pytest.raises(ValidationFailed) as exc:
        ctx.voyages.create({**base, "rotation_number": "R-002", "arrival_date": "2026-12-21 10:00",
                            "departure_date": "2026-12-21 09:00"})
    assert set(exc.value.errors) == {"departure_date"}
    with pytest.raises(ConfirmationRequired, match="ETD"):
        ctx.voyages.create({**base, "rotation_number": "R-003", "etd": "2026-12-19 00:00"})
    with pytest.raises(ConfirmationRequired, match="No rotation number"):
        ctx.voyages.create({"vessel_id": vessel_id})
    assert [r["vessel_name"] for r in ctx.voyages.list("test port")] == ["MV TEST OCEAN"]
    assert ctx.dashboard.stats().open_voyages == 1


def test_voyage_close_reopen_locks_voyage_and_cargo(ctx, vessel_id):
    vid = ctx.voyages.create({"vessel_id": vessel_id, "rotation_number": "R-001", "status": "ACTIVE"})
    cid = ctx.cargo.create({"voyage_id": vid, "description": "Steel coils", "quantity": "1500.250", "unit": "MT"})
    ctx.voyages.set_active(vid, False)
    assert ctx.voyages.get(vid)["status"] == "COMPLETED"
    with pytest.raises(RecordError, match="Reopen"):
        ctx.voyages.update(vid, {"next_port": "X"})
    with pytest.raises(RecordError, match="Reopen"):
        ctx.cargo.update(cid, {"quantity": "1"})
    with pytest.raises(RecordError, match="Reopen"):
        ctx.cargo.create({"voyage_id": vid, "description": "More"})
    ctx.voyages.set_active(vid, True)
    assert ctx.voyages.get(vid)["status"] == "ACTIVE"
    assert ctx.cargo.update(cid, {"quantity": "1500.300"}) == ["quantity"]
    assert "VOYAGE_CLOSED" in audit_actions(ctx) and "VOYAGE_REOPENED" in audit_actions(ctx)
    hist = ctx.voyages.history(vid)
    assert [h["revision"] for h in hist] == [1, 2, 3]


def test_cargo_preserves_units_and_precision(ctx, vessel_id):
    vid = ctx.voyages.create({"vessel_id": vessel_id, "rotation_number": "R-001"})
    with pytest.raises(ValidationFailed) as exc:
        ctx.cargo.create({"voyage_id": vid, "description": "Coal", "quantity": "50000"})
    assert "unit" in exc.value.errors
    a = ctx.cargo.create({"voyage_id": vid, "description": "Coal", "quantity": "50000.000", "unit": "MT"})
    b = ctx.cargo.create({"voyage_id": vid, "description": "Containers", "quantity": "12", "unit": "TEU"})
    rows = ctx.cargo.list(parent_id=vid)
    assert [(r["sequence"], r["quantity"], r["unit"]) for r in rows] == [(1, "50000.000", "MT"), (2, "12", "TEU")]
    ctx.cargo.set_active(a, False)
    assert [r["id"] for r in ctx.cargo.list(parent_id=vid)] == [b]
    assert ctx.cargo.history(a)[-1]["changes"]["is_active"] == {"old": 1, "new": 0}


def test_agency_and_contacts(ctx, vessel_id):
    with pytest.raises(ConfirmationRequired) as conf:
        ctx.agencies.create({"name": "Test Agency Pvt Ltd", "gst_number": "BAD", "email": "ops@test.invalid"})
    assert "GSTIN" in conf.value.warnings[0]
    with pytest.raises(ValidationFailed):
        ctx.agencies.create({"name": "Test Agency Pvt Ltd", "email": "not-an-email"})
    aid = ctx.agencies.create({"name": "Test Agency Pvt Ltd", "gst_number": "27AAAAA0000A1Z5",
                               "cin_number": "U12345MH2020PTC123456"})
    cid = ctx.contacts.create({"agency_id": aid, "name": "A. Tester", "designation": "Operations"})
    assert [r["id"] for r in ctx.contacts.list(parent_id=aid)] == [cid]
    vid = ctx.voyages.create({"vessel_id": vessel_id, "rotation_number": "R-1", "agency_id": aid})
    assert ctx.voyages.list()[0]["agency_name"] == "Test Agency Pvt Ltd"
    ctx.agencies.set_active(aid, False)
    with pytest.raises(ValidationFailed, match="archived"):
        ctx.voyages.update(vid, {"next_port": "Somewhere"})
    assert ctx.voyages.get(vid)["agency_id"] == aid  # never replaced automatically


def test_revisions_are_append_only(ctx, vessel_id):
    vid = ctx.voyages.create({"vessel_id": vessel_id, "rotation_number": "R-1"})
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        with ctx.db.transaction() as conn:
            conn.execute("UPDATE record_revisions SET changed_by = 'x' WHERE entity_id = ?", (vid,))
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        with ctx.db.transaction() as conn:
            conn.execute("DELETE FROM record_revisions")


def test_failed_write_leaves_no_partial_record(ctx, vessel_id, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("disk failure")
    monkeypatch.setattr(ctx.audit, "record", boom)
    with pytest.raises(RuntimeError):
        ctx.voyages.create({"vessel_id": vessel_id, "rotation_number": "R-1"})
    assert ctx.db.query("SELECT * FROM voyages") == []
    assert ctx.db.query("SELECT * FROM record_revisions") == []


def test_upgrade_from_milestone_1_preserves_records(paths):
    paths.ensure()
    db = Database(paths.database, migrations=MIGRATIONS[:1])
    db.migrate()
    now = utc_now()
    with db.transaction() as conn:
        conn.execute("INSERT INTO vessels (name, imo_number, grt, created_at, updated_at)"
                     " VALUES ('MV OLD', '9999993', '1234.50', ?, ?)", (now, now))
        conn.execute("INSERT INTO agencies (name, address, created_at, updated_at)"
                     " VALUES ('Old Agency', 'Line 1', ?, ?)", (now, now))
    db.close()
    db = Database(paths.database)
    assert db.migrate() == [m.version for m in MIGRATIONS[1:]]
    assert tuple(db.query_one("SELECT name, imo_number, grt FROM vessels")) == ("MV OLD", "9999993", "1234.50")
    assert tuple(db.query_one("SELECT name, address, gst_number FROM agencies")) == ("Old Agency", "Line 1", None)
    db.close()


def test_stale_form_cannot_overwrite_newer_save(ctx):
    vid = ctx.vessels.create(VESSEL)
    opened = ctx.vessels.current_revision(vid)
    ctx.vessels.update(vid, {"flag": "Elsewhere"}, expected_revision=opened)  # other window saves first
    with pytest.raises(RecordError, match="changed elsewhere"):
        ctx.vessels.update(vid, {**VESSEL, "nrt": "100"}, expected_revision=opened)
    row = ctx.vessels.get(vid)
    assert row["flag"] == "Elsewhere" and row["nrt"] is None
    vo = ctx.voyages.create({"vessel_id": vid, "rotation_number": "R-1"})
    rev = ctx.voyages.current_revision(vo)
    ctx.voyages.update(vo, {"next_port": "A"}, expected_revision=rev)
    with pytest.raises(RecordError, match="changed elsewhere"):
        ctx.voyages.update(vo, {"next_port": "B"}, expected_revision=rev)


def test_first_edit_of_untracked_record_keeps_original_values(ctx):
    from tests.conftest import insert_vessel
    vid = insert_vessel(ctx.db, imo_number="9999993", grt="1000.00")
    ctx.vessels.update(vid, {"grt": "1000.50"})
    hist = ctx.vessels.history(vid)
    assert list(hist[0]["changes"]) == ["(baseline)"] and hist[0]["snapshot"]["grt"] == "1000.00"
    assert hist[1]["changes"] == {"GRT": {"old": "1000.00", "new": "1000.50"}}
    now = "2026-01-01T00:00:00Z"
    with ctx.db.transaction() as conn:
        aid = conn.execute("INSERT INTO agencies (name, created_at, updated_at) VALUES ('Old', ?, ?)",
                           (now, now)).lastrowid
    ctx.agencies.set_active(aid, False)
    hist = ctx.agencies.history(aid)
    assert list(hist[0]["changes"]) == ["(baseline)"] and hist[1]["changes"]["is_active"] == {"old": 1, "new": 0}
