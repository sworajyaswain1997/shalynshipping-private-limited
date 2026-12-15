import sqlite3

import pytest

from shipdocs.db import DatabaseError
from shipdocs.services.audit import AuditAction


def _record(ctx, n=3):
    for i in range(n):
        with ctx.db.transaction() as conn:
            ctx.audit.record(conn, AuditAction.VESSEL_CREATED, entity_type="vessel",
                             entity_id=i, details={"name": f"MV DUMMY {i}"})


def test_initial_migration_is_audited(ctx):
    rows = ctx.audit.recent()
    assert rows[-1]["action"] == "DATABASE_MIGRATED"
    assert rows[-1]["actor"] == "test-user"


def test_chain_verifies(ctx):
    _record(ctx)
    status = ctx.audit.verify_chain()
    assert status.ok and status.entries == 4


def test_record_requires_transaction(ctx):
    with pytest.raises(DatabaseError):
        ctx.audit.record(ctx.db.conn, AuditAction.VESSEL_CREATED)


def test_audit_rolled_back_with_failed_change(ctx):
    before = len(ctx.audit.recent(100))
    with pytest.raises(RuntimeError):
        with ctx.db.transaction() as conn:
            ctx.audit.record(conn, AuditAction.VESSEL_MODIFIED)
            raise RuntimeError
    assert len(ctx.audit.recent(100)) == before


@pytest.mark.parametrize("sql", ["UPDATE audit_logs SET actor='x'", "DELETE FROM audit_logs"])
def test_audit_logs_are_append_only(ctx, sql):
    _record(ctx, 1)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        with ctx.db.transaction() as conn:
            conn.execute(sql)


def test_tampering_is_detected(ctx):
    _record(ctx)
    # Simulate tampering outside the application (triggers dropped by an attacker).
    conn = ctx.db.conn
    conn.execute("DROP TRIGGER trg_audit_logs_no_update")
    conn.execute("UPDATE audit_logs SET details_json='{\"name\":\"MV FORGED\"}' WHERE id=3")
    status = ctx.audit.verify_chain()
    assert not status.ok and status.first_broken_id == 3
