"""Vessel, voyage, cargo, agency and contact records.

Every write validates first, then changes the row, appends a full revision snapshot and
writes an audit entry in one transaction. Records are archived or closed, never deleted.
Possible problems that a person may legitimately override (e.g. a vessel with the same
name) are returned as warnings and require explicit confirmation.
"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from shipdocs.db import Database
from shipdocs.domain.fields import (
    AGENCY_FIELDS, CARGO_FIELDS, CIN_RE, CONTACT_FIELDS, GSTIN_RE, OPEN_VOYAGE_STATUSES,
    VESSEL_FIELDS, VOYAGE_FIELDS, FieldSpec, normalize, parse_when,
)
from shipdocs.services.audit import AuditAction, AuditLogger
from shipdocs.timeutil import utc_now


class RecordError(Exception):
    """A request that cannot be carried out (e.g. editing an archived vessel)."""


class ValidationFailed(RecordError):
    def __init__(self, errors: dict[str, str], warnings: list[str] | None = None):
        self.errors = errors
        self.warnings = warnings or []
        super().__init__("\n".join(errors.values()))


class ConfirmationRequired(RecordError):
    def __init__(self, warnings: list[str]):
        self.warnings = warnings
        super().__init__("\n".join(warnings))


def escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _norm_key(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip().casefold()


class RecordService:
    table: str
    entity: str
    fields: tuple[FieldSpec, ...]
    search_columns: tuple[str, ...] = ()
    order_by: str = "t.updated_at DESC"
    defaults: dict[str, Any] = {}
    created: AuditAction
    modified: AuditAction
    deactivated: AuditAction
    reactivated: AuditAction

    def __init__(self, db: Database, audit: AuditLogger):
        self.db = db
        self.audit = audit
        self.field_names = [f.name for f in self.fields]

    # ------------------------------------------------------------------ reading
    def get(self, record_id: int) -> sqlite3.Row:
        row = self.db.query_one(f"SELECT * FROM {self.table} WHERE id = ?", (record_id,))
        if row is None:
            raise RecordError(f"{self.entity.capitalize()} {record_id} does not exist.")
        return row

    def _select(self) -> str:
        return f"SELECT t.* FROM {self.table} t"

    def _state_sql(self, state: str) -> str:
        active = "t.is_active = 1"
        return {"active": active, "inactive": f"NOT ({active})", "all": "1"}[state]

    def list(self, text: str = "", state: str = "active", parent_id: int | None = None,
             limit: int = 1000) -> list[sqlite3.Row]:
        where = [self._state_sql(state)]
        params: dict[str, Any] = {"limit": limit}
        if parent_id is not None:
            where.append(f"t.{self.parent_column} = :parent")
            params["parent"] = parent_id
        if text.strip():
            params["p"] = f"%{escape_like(text.strip())}%"
            where.append("(" + " OR ".join(f"{c} LIKE :p ESCAPE '\\'" for c in self.search_columns) + ")")
        return self.db.query(
            f"{self._select()} WHERE {' AND '.join(where)} ORDER BY {self.order_by} LIMIT :limit", params)

    def is_active(self, row: sqlite3.Row) -> bool:
        return bool(row["is_active"])

    # --------------------------------------------------------------- validation
    def validate(self, data: dict[str, Any], record_id: int | None = None
                 ) -> tuple[dict[str, Any], dict[str, str], list[str]]:
        merged: dict[str, Any] = dict(self.defaults) if record_id is None else {}
        if record_id is not None:
            existing = self.get(record_id)
            merged = {k: existing[k] for k in self.field_names}
        unknown = set(data) - set(self.field_names)
        if unknown:
            raise RecordError(f"Unknown field(s): {', '.join(sorted(unknown))}")
        merged.update(data)
        clean: dict[str, Any] = {}
        errors: dict[str, str] = {}
        for spec in self.fields:
            value, err = normalize(spec, merged.get(spec.name))
            clean[spec.name] = value
            if err:
                errors[spec.name] = err
        warnings: list[str] = []
        if not errors:
            self._check(clean, record_id, errors, warnings)
        return clean, errors, warnings

    def _check(self, clean: dict, record_id: int | None, errors: dict, warnings: list) -> None:
        """Entity-specific rules."""

    def _check_editable(self, row: sqlite3.Row) -> None:
        if not self.is_active(row):
            raise RecordError(f"This {self.entity} is archived. Restore it before editing.")

    # ------------------------------------------------------------------- writes
    def create(self, data: dict[str, Any], *, accept_warnings: bool = False) -> int:
        clean, errors, warnings = self.validate(data)
        self._raise_if_invalid(errors, warnings, accept_warnings)
        clean.update(self._extra_insert_values(clean))
        now = utc_now()
        clean["created_at"] = clean["updated_at"] = now
        cols = ", ".join(clean)
        marks = ", ".join(f":{k}" for k in clean)
        with self.db.transaction() as conn:
            try:
                new_id = conn.execute(f"INSERT INTO {self.table} ({cols}) VALUES ({marks})", clean).lastrowid
            except sqlite3.IntegrityError as exc:
                raise ValidationFailed({"_": f"The record could not be saved: {exc}"}) from exc
            self._write_revision(conn, new_id)
            details = {k: v for k, v in clean.items() if v is not None and k not in ("created_at", "updated_at")}
            if warnings:
                details["accepted_warnings"] = warnings
            self.audit.record(conn, self.created, entity_type=self.entity, entity_id=new_id, details=details)
        return new_id

    def update(self, record_id: int, data: dict[str, Any], *, accept_warnings: bool = False,
               expected_revision: int | None = None) -> list[str]:
        """Apply changes; returns the names of the fields that actually changed.

        ``expected_revision`` (from ``current_revision`` when a form was opened) makes the save fail
        instead of overwriting changes saved meanwhile by another window or instance."""
        existing = self.get(record_id)
        self._check_editable(existing)
        clean, errors, warnings = self.validate(data, record_id)
        changes = {k: {"old": existing[k], "new": v} for k, v in clean.items() if existing[k] != v}
        if not changes:
            return []
        self._raise_if_invalid(errors, warnings, accept_warnings)
        sets = ", ".join(f"{k} = :{k}" for k in changes)
        params = {k: clean[k] for k in changes} | {"id": record_id, "updated_at": utc_now()}
        with self.db.transaction() as conn:
            if expected_revision is not None and self._max_revision(conn, record_id) != expected_revision:
                raise RecordError(f"This {self.entity} was changed elsewhere after you opened it. Nothing was "
                                  "saved. Close the form and open the record again to see the latest values.")
            self._ensure_baseline(conn, record_id)
            try:
                conn.execute(f"UPDATE {self.table} SET {sets}, updated_at = :updated_at WHERE id = :id", params)
            except sqlite3.IntegrityError as exc:
                raise ValidationFailed({"_": f"The record could not be saved: {exc}"}) from exc
            self._write_revision(conn, record_id)
            details: dict[str, Any] = {"changes": changes}
            if warnings:
                details["accepted_warnings"] = warnings
            self.audit.record(conn, self.modified, entity_type=self.entity, entity_id=record_id, details=details)
        return list(changes)

    def set_active(self, record_id: int, active: bool) -> None:
        row = self.get(record_id)
        if self.is_active(row) == active:
            return
        self._before_set_active(row, active)
        with self.db.transaction() as conn:
            self._ensure_baseline(conn, record_id)
            conn.execute(f"UPDATE {self.table} SET {self._active_assignment(active)}, updated_at = ? WHERE id = ?",
                         (utc_now(), record_id))
            self._write_revision(conn, record_id)
            self.audit.record(conn, self.reactivated if active else self.deactivated,
                              entity_type=self.entity, entity_id=record_id)

    def _active_assignment(self, active: bool) -> str:
        return f"is_active = {int(active)}"

    def _before_set_active(self, row: sqlite3.Row, active: bool) -> None:
        pass

    def _extra_insert_values(self, clean: dict) -> dict:
        return {}

    @staticmethod
    def _raise_if_invalid(errors: dict, warnings: list, accept_warnings: bool) -> None:
        if errors:
            raise ValidationFailed(errors, warnings)
        if warnings and not accept_warnings:
            raise ConfirmationRequired(warnings)

    # ------------------------------------------------------------------ history
    def current_revision(self, record_id: int) -> int:
        return self._max_revision(self.db.conn, record_id)

    def _max_revision(self, conn: sqlite3.Connection, record_id: int) -> int:
        return conn.execute("SELECT COALESCE(MAX(revision), 0) FROM record_revisions WHERE entity_type = ? AND"
                            " entity_id = ?", (self.entity, record_id)).fetchone()[0]

    def _ensure_baseline(self, conn: sqlite3.Connection, record_id: int) -> None:
        """Records created before history tracking (e.g. by an older version) get a snapshot of their
        current values before the first change, so History can show the original values."""
        if self._max_revision(conn, record_id) == 0:
            self._write_revision(conn, record_id, baseline=True)

    def _snapshot(self, conn: sqlite3.Connection, record_id: int, baseline: bool) -> str:
        data = dict(conn.execute(f"SELECT * FROM {self.table} WHERE id = ?", (record_id,)).fetchone())
        if baseline:
            data["_baseline"] = True
        return json.dumps(data, ensure_ascii=False, sort_keys=True)

    def _write_revision(self, conn: sqlite3.Connection, record_id: int, baseline: bool = False) -> None:
        snapshot = self._snapshot(conn, record_id, baseline)
        nxt = conn.execute(
            "SELECT COALESCE(MAX(revision), 0) + 1 FROM record_revisions WHERE entity_type = ? AND entity_id = ?",
            (self.entity, record_id)).fetchone()[0]
        conn.execute(
            "INSERT INTO record_revisions (entity_type, entity_id, revision, snapshot_json, changed_by, changed_at)"
            " VALUES (?, ?, ?, ?, ?, ?)", (self.entity, record_id, nxt, snapshot, self.audit.actor, utc_now()))

    def _revision_rows(self, record_id: int) -> list[sqlite3.Row]:
        return self.db.query(
            "SELECT revision, snapshot_json, changed_by, changed_at FROM record_revisions"
            " WHERE entity_type = ? AND entity_id = ? ORDER BY revision", (self.entity, record_id))

    def history(self, record_id: int) -> list[dict[str, Any]]:
        """Revisions oldest first, each with the field changes relative to the previous one."""
        out, prev = [], None
        labels = {f.name: f.label for f in self.fields}
        for r in self._revision_rows(record_id):
            snap = json.loads(r["snapshot_json"])
            if prev is None:
                changes = {"(baseline)" if snap.get("_baseline") else "(created)": {"old": None, "new": None}}
            else:
                changes = {labels.get(k, k): {"old": prev.get(k), "new": v} for k, v in snap.items()
                           if k != "updated_at" and not k.startswith("_") and prev.get(k) != v}
            out.append({"revision": r["revision"], "changed_by": r["changed_by"],
                        "changed_at": r["changed_at"], "changes": changes, "snapshot": snap})
            prev = snap
        return out


class VesselService(RecordService):
    table, entity, fields = "vessels", "vessel", VESSEL_FIELDS
    search_columns = ("t.name", "t.previous_name", "t.imo_number", "t.mmsi_number", "t.call_sign",
                      "t.flag", "t.shipping_line")
    order_by = "t.name COLLATE NOCASE"
    created, modified = AuditAction.VESSEL_CREATED, AuditAction.VESSEL_MODIFIED
    deactivated, reactivated = AuditAction.VESSEL_ARCHIVED, AuditAction.VESSEL_RESTORED

    def _state_sql(self, state: str) -> str:
        return {"active": "t.is_archived = 0", "inactive": "t.is_archived = 1", "all": "1"}[state]

    def is_active(self, row: sqlite3.Row) -> bool:
        return not row["is_archived"]

    def _active_assignment(self, active: bool) -> str:
        return f"is_archived = {int(not active)}"

    def _check(self, clean, record_id, errors, warnings):
        others = self.db.query("SELECT id, name, imo_number, mmsi_number, call_sign, is_archived FROM vessels"
                               " WHERE id IS NOT ?", (record_id,))
        for o in others:
            tag = f"'{o['name']}'" + (" (archived)" if o["is_archived"] else "")
            if clean["imo_number"] and o["imo_number"] == clean["imo_number"]:
                errors["imo_number"] = f"IMO number {clean['imo_number']} is already used by vessel {tag}."
            if clean["mmsi_number"] and o["mmsi_number"] == clean["mmsi_number"]:
                warnings.append(f"MMSI {clean['mmsi_number']} is already recorded for vessel {tag}.")
            if clean["call_sign"] and _norm_key(o["call_sign"]) == _norm_key(clean["call_sign"]):
                warnings.append(f"Call sign {clean['call_sign']} is already recorded for vessel {tag}.")
            if _norm_key(o["name"]) == _norm_key(clean["name"]):
                warnings.append(f"Another vessel is already named {tag}.")
        if not clean["imo_number"]:
            warnings.append("No IMO number entered. Documents requiring the IMO number cannot be generated.")

    def _write_revision(self, conn, record_id, baseline=False):
        nxt = conn.execute("SELECT COALESCE(MAX(revision), 0) + 1 FROM vessel_revisions WHERE vessel_id = ?",
                           (record_id,)).fetchone()[0]
        conn.execute("INSERT INTO vessel_revisions (vessel_id, revision, snapshot_json, changed_by, changed_at)"
                     " VALUES (?, ?, ?, ?, ?)",
                     (record_id, nxt, self._snapshot(conn, record_id, baseline), self.audit.actor, utc_now()))

    def _max_revision(self, conn, record_id):
        return conn.execute("SELECT COALESCE(MAX(revision), 0) FROM vessel_revisions WHERE vessel_id = ?",
                            (record_id,)).fetchone()[0]

    def _revision_rows(self, record_id):
        return self.db.query("SELECT revision, snapshot_json, changed_by, changed_at FROM vessel_revisions"
                             " WHERE vessel_id = ? ORDER BY revision", (record_id,))


class AgencyService(RecordService):
    table, entity, fields = "agencies", "agency", AGENCY_FIELDS
    search_columns = ("t.name", "t.email", "t.telephone", "t.gst_number", "t.cin_number")
    order_by = "t.name COLLATE NOCASE"
    created, modified = AuditAction.AGENCY_CREATED, AuditAction.AGENCY_MODIFIED
    deactivated, reactivated = AuditAction.AGENCY_ARCHIVED, AuditAction.AGENCY_RESTORED

    def _check(self, clean, record_id, errors, warnings):
        for o in self.db.query("SELECT name FROM agencies WHERE id IS NOT ?", (record_id,)):
            if _norm_key(o["name"]) == _norm_key(clean["name"]):
                warnings.append(f"An agency named '{o['name']}' already exists.")
        if clean["gst_number"] and not GSTIN_RE.match(clean["gst_number"]):
            warnings.append(f"GST number {clean['gst_number']} does not match the 15-character GSTIN format.")
        if clean["cin_number"] and not CIN_RE.match(clean["cin_number"]):
            warnings.append(f"CIN {clean['cin_number']} does not match the 21-character CIN format.")


class ContactService(RecordService):
    table, entity, fields = "agency_contacts", "contact", CONTACT_FIELDS
    parent_column = "agency_id"
    search_columns = ("t.name", "t.designation", "t.email", "t.telephone")
    order_by = "t.name COLLATE NOCASE"
    created, modified = AuditAction.CONTACT_CREATED, AuditAction.CONTACT_MODIFIED
    deactivated, reactivated = AuditAction.CONTACT_REMOVED, AuditAction.CONTACT_RESTORED

    def _check(self, clean, record_id, errors, warnings):
        agency = self.db.query_one("SELECT is_active FROM agencies WHERE id = ?", (clean["agency_id"],))
        if agency is None:
            errors["agency_id"] = "The selected agency does not exist."


class VoyageService(RecordService):
    table, entity, fields = "voyages", "voyage", VOYAGE_FIELDS
    parent_column = "vessel_id"
    search_columns = ("v.name", "v.imo_number", "t.rotation_number", "t.port_call_reference",
                      "t.arrival_port", "t.departure_port", "t.previous_port", "t.next_port")
    order_by = "COALESCE(t.eta, t.rotation_date, t.created_at) DESC"
    defaults = {"status": "DRAFT"}
    created, modified = AuditAction.VOYAGE_CREATED, AuditAction.VOYAGE_MODIFIED
    deactivated, reactivated = AuditAction.VOYAGE_CLOSED, AuditAction.VOYAGE_REOPENED

    def _select(self):
        return ("SELECT t.*, v.name AS vessel_name, v.imo_number AS vessel_imo, a.name AS agency_name"
                " FROM voyages t JOIN vessels v ON v.id = t.vessel_id LEFT JOIN agencies a ON a.id = t.agency_id")

    def _state_sql(self, state):
        open_ = "t.status IN ('DRAFT', 'ACTIVE')"
        return {"active": open_, "inactive": f"NOT ({open_})", "all": "1"}[state]

    def is_active(self, row):
        return row["status"] in OPEN_VOYAGE_STATUSES

    def _active_assignment(self, active):
        return "status = 'ACTIVE'" if active else "status = 'COMPLETED'"

    def _check_editable(self, row):
        if not self.is_active(row):
            raise RecordError(f"This voyage is {row['status'].lower()}. Reopen it before editing.")

    def _before_set_active(self, row, active):
        if active:
            vessel = self.db.query_one("SELECT is_archived, name FROM vessels WHERE id = ?", (row["vessel_id"],))
            if vessel["is_archived"]:
                raise RecordError(f"Vessel '{vessel['name']}' is archived. Restore it before reopening the voyage.")

    def label(self, row: sqlite3.Row) -> str:
        rot = row["rotation_number"] or f"voyage #{row['id']}"
        return f"{row['vessel_name']} · {rot}" if "vessel_name" in row.keys() else rot

    def _check(self, clean, record_id, errors, warnings):
        vessel = self.db.query_one("SELECT name, is_archived FROM vessels WHERE id = ?", (clean["vessel_id"],))
        if vessel is None:
            errors["vessel_id"] = "The selected vessel does not exist."
            return
        if vessel["is_archived"]:
            errors["vessel_id"] = f"Vessel '{vessel['name']}' is archived."
        if clean["agency_id"] is not None:
            agency = self.db.query_one("SELECT name, is_active FROM agencies WHERE id = ?", (clean["agency_id"],))
            if agency is None:
                errors["agency_id"] = "The selected agent does not exist."
            elif not agency["is_active"]:
                errors["agency_id"] = f"Agency '{agency['name']}' is archived."
        if clean["rotation_number"]:
            dup = self.db.query_one(
                "SELECT id FROM voyages WHERE vessel_id = ? AND rotation_number = ? AND id IS NOT ?",
                (clean["vessel_id"], clean["rotation_number"], record_id))
            if dup:
                errors["rotation_number"] = (f"Rotation number {clean['rotation_number']} already exists "
                                             f"for vessel '{vessel['name']}'.")
        else:
            warnings.append("No rotation number entered.")
        if _before(clean["departure_date"], clean["arrival_date"]):
            errors["departure_date"] = "Departure date is before the arrival date."
        for a, b in (("eta", "etb"), ("etb", "etd"), ("eta", "etd")):
            if _before(clean[b], clean[a]):
                warnings.append(f"{b.upper()} ({clean[b]}) is before {a.upper()} ({clean[a]}).")


def _before(later: str | None, earlier: str | None) -> bool:
    """True when ``later`` is definitely before ``earlier``. Date-only values compare by day."""
    if not later or not earlier:
        return False
    a, b = parse_when(later), parse_when(earlier)
    if len(later) == 10 or len(earlier) == 10:
        return a.date() < b.date()
    return a < b


class CargoService(RecordService):
    table, entity, fields = "cargo", "cargo", CARGO_FIELDS
    parent_column = "voyage_id"
    search_columns = ("t.description", "t.shipper", "t.consignee", "t.loading_port", "t.discharging_port")
    order_by = "t.sequence"
    created, modified = AuditAction.CARGO_CREATED, AuditAction.CARGO_MODIFIED
    deactivated, reactivated = AuditAction.CARGO_REMOVED, AuditAction.CARGO_RESTORED

    def _voyage(self, voyage_id: int) -> sqlite3.Row | None:
        return self.db.query_one("SELECT id, status, rotation_number FROM voyages WHERE id = ?", (voyage_id,))

    def _require_open_voyage(self, voyage_id: int) -> None:
        v = self._voyage(voyage_id)
        if v is not None and v["status"] not in OPEN_VOYAGE_STATUSES:
            raise RecordError(f"The voyage is {v['status'].lower()}. Reopen it before changing its cargo.")

    def _check_editable(self, row):
        super()._check_editable(row)
        self._require_open_voyage(row["voyage_id"])

    def _before_set_active(self, row, active):
        self._require_open_voyage(row["voyage_id"])

    def _check(self, clean, record_id, errors, warnings):
        if self._voyage(clean["voyage_id"]) is None:
            errors["voyage_id"] = "The selected voyage does not exist."
            return
        if record_id is None:
            self._require_open_voyage(clean["voyage_id"])
        if clean["quantity"] and not clean["unit"]:
            errors["unit"] = "Enter the unit of measurement for the cargo quantity. Units are never assumed."

    def _extra_insert_values(self, clean):
        nxt = self.db.query_one("SELECT COALESCE(MAX(sequence), 0) + 1 FROM cargo WHERE voyage_id = ?",
                                (clean["voyage_id"],))[0]
        return {"sequence": nxt}
