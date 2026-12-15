"""Read-only queries backing the dashboard."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from shipdocs.db import Database


@dataclass(frozen=True)
class DashboardStats:
    vessels: int
    open_voyages: int
    templates_enabled: int
    templates_total: int
    documents_pending_approval: int
    documents_red: int
    documents_yellow: int


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class DashboardService:
    def __init__(self, db: Database):
        self.db = db

    def stats(self) -> DashboardStats:
        one = lambda sql: self.db.query_one(sql)[0]  # noqa: E731
        return DashboardStats(
            vessels=one("SELECT COUNT(*) FROM vessels WHERE is_archived = 0"),
            open_voyages=one("SELECT COUNT(*) FROM voyages WHERE status IN ('DRAFT', 'ACTIVE')"),
            templates_enabled=one("SELECT COUNT(*) FROM templates WHERE is_enabled = 1"),
            templates_total=one("SELECT COUNT(*) FROM templates"),
            documents_pending_approval=one(
                "SELECT COUNT(*) FROM generated_documents"
                " WHERE approval_status = 'PENDING' AND status <> 'FAILED'"),
            documents_red=one(
                "SELECT COUNT(*) FROM generated_documents"
                " WHERE approval_status = 'PENDING' AND verification_status = 'RED'"),
            documents_yellow=one(
                "SELECT COUNT(*) FROM generated_documents"
                " WHERE approval_status = 'PENDING' AND verification_status = 'YELLOW'"),
        )

    def search_vessels(self, text: str, limit: int = 50) -> list[sqlite3.Row]:
        text = text.strip()
        if not text:
            return self.db.query(
                "SELECT id, name, imo_number, call_sign, flag, vessel_type FROM vessels"
                " WHERE is_archived = 0 ORDER BY updated_at DESC LIMIT ?", (limit,))
        pattern = f"%{_escape_like(text)}%"
        return self.db.query(
            "SELECT id, name, imo_number, call_sign, flag, vessel_type FROM vessels"
            " WHERE is_archived = 0 AND (name LIKE :p ESCAPE '\\' OR imo_number LIKE :p ESCAPE '\\'"
            " OR call_sign LIKE :p ESCAPE '\\' OR previous_name LIKE :p ESCAPE '\\')"
            " ORDER BY name LIMIT :limit", {"p": pattern, "limit": limit})
