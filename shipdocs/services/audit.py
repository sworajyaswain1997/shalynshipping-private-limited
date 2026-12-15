"""Append-only, hash-chained audit log.

Each entry stores the SHA-256 of its own content plus the previous entry's hash,
so any later modification or removal of history is detectable by verify_chain().
UPDATE/DELETE on audit_logs is additionally blocked by database triggers.
"""

from __future__ import annotations

import getpass
import json
import sqlite3
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from typing import Any

from shipdocs.db import Database, DatabaseError
from shipdocs.timeutil import utc_now


class AuditAction(StrEnum):
    VESSEL_CREATED = "VESSEL_CREATED"
    VESSEL_MODIFIED = "VESSEL_MODIFIED"
    VESSEL_ARCHIVED = "VESSEL_ARCHIVED"
    VESSEL_RESTORED = "VESSEL_RESTORED"
    VOYAGE_CREATED = "VOYAGE_CREATED"
    VOYAGE_MODIFIED = "VOYAGE_MODIFIED"
    VOYAGE_CLOSED = "VOYAGE_CLOSED"
    VOYAGE_REOPENED = "VOYAGE_REOPENED"
    CARGO_CREATED = "CARGO_CREATED"
    CARGO_MODIFIED = "CARGO_MODIFIED"
    CARGO_REMOVED = "CARGO_REMOVED"
    CARGO_RESTORED = "CARGO_RESTORED"
    AGENCY_CREATED = "AGENCY_CREATED"
    AGENCY_MODIFIED = "AGENCY_MODIFIED"
    AGENCY_ARCHIVED = "AGENCY_ARCHIVED"
    AGENCY_RESTORED = "AGENCY_RESTORED"
    CONTACT_CREATED = "CONTACT_CREATED"
    CONTACT_MODIFIED = "CONTACT_MODIFIED"
    CONTACT_REMOVED = "CONTACT_REMOVED"
    CONTACT_RESTORED = "CONTACT_RESTORED"
    TEMPLATE_IMPORTED = "TEMPLATE_IMPORTED"
    TEMPLATE_VERSION_ADDED = "TEMPLATE_VERSION_ADDED"
    TEMPLATE_MODIFIED = "TEMPLATE_MODIFIED"
    TEMPLATE_ARCHIVED = "TEMPLATE_ARCHIVED"
    TEMPLATE_RESTORED = "TEMPLATE_RESTORED"
    TEMPLATE_INTEGRITY_FAILED = "TEMPLATE_INTEGRITY_FAILED"
    MAPPING_CREATED = "MAPPING_CREATED"
    MAPPING_MODIFIED = "MAPPING_MODIFIED"
    MAPPING_REMOVED = "MAPPING_REMOVED"
    MAPPINGS_APPROVED = "MAPPINGS_APPROVED"
    MAPPINGS_REVOKED = "MAPPINGS_REVOKED"
    DOCUMENTS_GENERATED = "DOCUMENTS_GENERATED"
    VERIFICATION_COMPLETED = "VERIFICATION_COMPLETED"
    DOCUMENT_APPROVED = "DOCUMENT_APPROVED"
    DOCUMENT_REJECTED = "DOCUMENT_REJECTED"
    DOCUMENT_RETURNED = "DOCUMENT_RETURNED"
    SETTINGS_CHANGED = "SETTINGS_CHANGED"
    BACKUP_CREATED = "BACKUP_CREATED"
    DATABASE_MIGRATED = "DATABASE_MIGRATED"


def current_os_user() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return "unknown"


def _entry_hash(prev_hash: str | None, occurred_at: str, actor: str, action: str,
                entity_type: str | None, entity_id: str | None, details_json: str | None) -> str:
    payload = json.dumps(
        [prev_hash, occurred_at, actor, action, entity_type, entity_id, details_json],
        ensure_ascii=False, separators=(",", ":"),
    )
    return sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ChainStatus:
    ok: bool
    entries: int
    first_broken_id: int | None = None


class AuditLogger:
    def __init__(self, db: Database, actor: str | None = None):
        self.db = db
        self.actor = actor or current_os_user()

    def record(self, conn: sqlite3.Connection, action: AuditAction, *,
               entity_type: str | None = None, entity_id: Any = None,
               details: dict[str, Any] | None = None) -> int:
        """Write an entry using the caller's open transaction so the audited change
        and its audit entry commit (or roll back) together."""
        if not conn.in_transaction:
            raise DatabaseError("Audit entries must be written inside a transaction")
        prev = conn.execute("SELECT row_hash FROM audit_logs ORDER BY id DESC LIMIT 1").fetchone()
        prev_hash = prev[0] if prev else None
        occurred_at = utc_now()
        entity_id_s = None if entity_id is None else str(entity_id)
        details_json = (
            None if details is None
            else json.dumps(details, ensure_ascii=False, sort_keys=True, default=str)
        )
        row_hash = _entry_hash(prev_hash, occurred_at, self.actor, str(action),
                               entity_type, entity_id_s, details_json)
        cur = conn.execute(
            "INSERT INTO audit_logs (occurred_at, actor, action, entity_type, entity_id,"
            " details_json, prev_hash, row_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (occurred_at, self.actor, str(action), entity_type, entity_id_s,
             details_json, prev_hash, row_hash),
        )
        return cur.lastrowid

    def recent(self, limit: int = 20) -> list[sqlite3.Row]:
        return self.db.query(
            "SELECT id, occurred_at, actor, action, entity_type, entity_id, details_json"
            " FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,))

    def verify_chain(self) -> ChainStatus:
        prev_hash = None
        count = 0
        for row in self.db.conn.execute("SELECT * FROM audit_logs ORDER BY id"):
            count += 1
            expected = _entry_hash(prev_hash, row["occurred_at"], row["actor"], row["action"],
                                   row["entity_type"], row["entity_id"], row["details_json"])
            if row["prev_hash"] != prev_hash or row["row_hash"] != expected:
                return ChainStatus(False, count, row["id"])
            prev_hash = row["row_hash"]
        return ChainStatus(True, count)
