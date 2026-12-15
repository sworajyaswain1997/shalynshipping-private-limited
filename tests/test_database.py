import sqlite3

import pytest

from shipdocs.db import Database, MigrationError
from shipdocs.db.migrations import MIGRATIONS, Migration
from shipdocs.timeutil import utc_now
from tests.conftest import insert_vessel

EXPECTED_TABLES = {
    "vessels", "vessel_revisions", "voyages", "cargo", "agencies", "templates",
    "template_versions", "template_mappings", "generation_runs", "generated_documents",
    "verification_results", "approvals", "audit_logs", "application_settings",
    "schema_migrations",
}


def test_all_tables_created(ctx):
    names = {r[0] for r in ctx.db.query("SELECT name FROM sqlite_master WHERE type='table'")}
    assert EXPECTED_TABLES <= names
    assert ctx.db.schema_version() == MIGRATIONS[-1].version


def test_pragmas(ctx):
    assert ctx.db.query_one("PRAGMA foreign_keys")[0] == 1
    assert ctx.db.query_one("PRAGMA journal_mode")[0] == "wal"
    assert ctx.db.integrity_check() == "ok"


def test_migrate_is_idempotent(ctx):
    assert ctx.db.migrate() == []


def test_transaction_rolls_back_on_error(ctx):
    with pytest.raises(RuntimeError):
        with ctx.db.transaction() as conn:
            conn.execute("INSERT INTO agencies (name, created_at, updated_at) VALUES ('A', ?, ?)",
                         (utc_now(), utc_now()))
            raise RuntimeError("boom")
    assert ctx.db.query_one("SELECT COUNT(*) FROM agencies")[0] == 0
    assert not ctx.db.conn.in_transaction


def test_nested_transaction_rejected(ctx):
    with ctx.db.transaction():
        with pytest.raises(Exception, match="Nested"):
            with ctx.db.transaction():
                pass


@pytest.mark.parametrize("imo", ["123456", "12345678", "12345A7", ""])
def test_invalid_imo_rejected(ctx, imo):
    with pytest.raises(sqlite3.IntegrityError):
        insert_vessel(ctx.db, imo_number=imo)


def test_duplicate_imo_rejected(ctx):
    insert_vessel(ctx.db)
    with pytest.raises(sqlite3.IntegrityError):
        insert_vessel(ctx.db, name="MV OTHER")


def test_blank_vessel_name_rejected(ctx):
    with pytest.raises(sqlite3.IntegrityError):
        insert_vessel(ctx.db, name="   ")


def test_decimal_values_stored_exactly(ctx):
    vid = insert_vessel(ctx.db, grt="32456.70")
    assert ctx.db.query_one("SELECT grt FROM vessels WHERE id=?", (vid,))[0] == "32456.70"


def test_voyage_requires_existing_vessel(ctx):
    now = utc_now()
    with pytest.raises(sqlite3.IntegrityError):
        with ctx.db.transaction() as conn:
            conn.execute("INSERT INTO voyages (vessel_id, created_at, updated_at) VALUES (999, ?, ?)",
                         (now, now))


def test_vessel_with_voyage_cannot_be_deleted(ctx):
    vid = insert_vessel(ctx.db)
    now = utc_now()
    with ctx.db.transaction() as conn:
        conn.execute("INSERT INTO voyages (vessel_id, rotation_number, created_at, updated_at)"
                     " VALUES (?, 'ROT-TEST-1', ?, ?)", (vid, now, now))
    with pytest.raises(sqlite3.IntegrityError):
        with ctx.db.transaction() as conn:
            conn.execute("DELETE FROM vessels WHERE id=?", (vid,))


def _make_document(ctx, verification_status):
    now = utc_now()
    vid = insert_vessel(ctx.db, imo_number=None, name=f"MV DOC {verification_status}")
    with ctx.db.transaction() as conn:
        voy = conn.execute("INSERT INTO voyages (vessel_id, created_at, updated_at) VALUES (?, ?, ?)",
                           (vid, now, now)).lastrowid
        tpl = conn.execute("INSERT INTO templates (name, file_format, created_at, updated_at)"
                           " VALUES ('Dummy', 'DOCX', ?, ?)", (now, now)).lastrowid
        tv = conn.execute(
            "INSERT INTO template_versions (template_id, version, original_filename, stored_path,"
            " sha256, file_size, imported_by, imported_at) VALUES (?, 1, 'a.docx', ?, ?, 1, 't', ?)",
            (tpl, f"t/{verification_status}.docx", "0" * 64, now)).lastrowid
        run = conn.execute(
            "INSERT INTO generation_runs (voyage_id, started_by, started_at, output_dir,"
            " input_snapshot_json) VALUES (?, 't', ?, ?, '{}')",
            (voy, now, f"/out/{verification_status}")).lastrowid
        return conn.execute(
            "INSERT INTO generated_documents (generation_run_id, template_version_id, status,"
            " verification_status, created_at) VALUES (?, ?, 'GENERATED', ?, ?)",
            (run, tv, verification_status, now)).lastrowid


@pytest.mark.parametrize("status", ["RED", "PENDING"])
def test_cannot_approve_red_or_unverified_document(ctx, status):
    doc = _make_document(ctx, status)
    with pytest.raises(sqlite3.IntegrityError, match="cannot be approved"):
        with ctx.db.transaction() as conn:
            conn.execute(
                "INSERT INTO approvals (generated_document_id, decision, decided_by, decided_at,"
                " verification_status_at_decision) VALUES (?, 'APPROVED', 'u', ?, ?)",
                (doc, utc_now(), status))
    with pytest.raises(sqlite3.IntegrityError, match="cannot be approved"):
        with ctx.db.transaction() as conn:
            conn.execute("UPDATE generated_documents SET approval_status='APPROVED' WHERE id=?", (doc,))


def test_green_document_can_be_approved_and_approval_is_append_only(ctx):
    doc = _make_document(ctx, "GREEN")
    with ctx.db.transaction() as conn:
        aid = conn.execute(
            "INSERT INTO approvals (generated_document_id, decision, decided_by, decided_at,"
            " verification_status_at_decision) VALUES (?, 'APPROVED', 'u', ?, 'GREEN')",
            (doc, utc_now())).lastrowid
    for sql in ("UPDATE approvals SET decision='REJECTED' WHERE id=?", "DELETE FROM approvals WHERE id=?"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            with ctx.db.transaction() as conn:
                conn.execute(sql, (aid,))


def test_mapping_requires_target_unless_protected(ctx):
    now = utc_now()
    with ctx.db.transaction() as conn:
        tpl = conn.execute("INSERT INTO templates (name, file_format, created_at, updated_at)"
                           " VALUES ('M', 'DOCX', ?, ?)", (now, now)).lastrowid
        tv = conn.execute(
            "INSERT INTO template_versions (template_id, version, original_filename, stored_path,"
            " sha256, file_size, imported_by, imported_at) VALUES (?, 1, 'm.docx', 'm/1', ?, 1, 't', ?)",
            (tpl, "a" * 64, now)).lastrowid
        conn.execute("INSERT INTO template_mappings (template_version_id, source_text, is_protected,"
                     " created_at, updated_at) VALUES (?, 'PORT AUTHORITY', 1, ?, ?)", (tv, now, now))
    with pytest.raises(sqlite3.IntegrityError):
        with ctx.db.transaction() as conn:
            conn.execute("INSERT INTO template_mappings (template_version_id, source_text,"
                         " created_at, updated_at) VALUES (?, 'OLD NAME', ?, ?)", (tv, now, now))
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        with ctx.db.transaction() as conn:
            conn.execute("UPDATE template_versions SET sha256=? WHERE id=?", ("b" * 64, tv))


def test_tampered_migration_refuses_to_start(paths):
    paths.ensure()
    db = Database(paths.database)
    db.migrate()
    db.close()
    tampered = (Migration(1, MIGRATIONS[0].name, MIGRATIONS[0].sql + "\n-- edited"),)
    db2 = Database(paths.database, migrations=tampered)
    with pytest.raises(MigrationError, match="does not match"):
        db2.migrate()
    db2.close()


def test_newer_database_refuses_to_start(paths):
    paths.ensure()
    db = Database(paths.database)
    db.migrate()
    with db.transaction() as conn:
        conn.execute("INSERT INTO schema_migrations VALUES (999, 'future', 'x', ?)", (utc_now(),))
    db.close()
    db2 = Database(paths.database)
    with pytest.raises(MigrationError, match="newer"):
        db2.migrate()
    db2.close()


def test_failed_migration_rolls_back(paths):
    paths.ensure()
    nxt = len(MIGRATIONS) + 1
    bad = MIGRATIONS + (Migration(nxt, "broken", "CREATE TABLE ok_table (id INTEGER); SELECT * FROM nope;"),)
    db = Database(paths.database, migrations=bad)
    with pytest.raises(MigrationError, match="broken"):
        db.migrate()
    assert db.schema_version() == nxt - 1
    assert db.query_one("SELECT 1 FROM sqlite_master WHERE name='ok_table'") is None
    db.close()
