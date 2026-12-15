"""Template registry, protected original store, analysis and field mappings.

Originals are copied into the template store, checksummed, made read-only and never opened
for writing. Each import or new version is an immutable ``template_versions`` row.
Mappings belong to one template version; a version is production-ready only when a person has
approved its exact mapping set (see ``mapping_approvals``).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shipdocs.db import Database
from shipdocs.domain.catalog import AS_ENTERED, formats_for, lookup
from shipdocs.engine.analysis import WORD_SCOPES, Analysis, analyze
from shipdocs.engine.formats import FormatProblem, identify
from shipdocs.services.audit import AuditAction, AuditLogger
from shipdocs.services.records import ConfirmationRequired, RecordError, ValidationFailed, escape_like
from shipdocs.timeutil import utc_now

DEFAULT_CATEGORIES = ("Port", "Customs", "Immigration", "Port Health", "Cargo", "Vessel", "Agency",
                      "Crew", "Security", "Other")
PROTECTION_LEVELS = ("STANDARD", "PROTECTED_OFFICIAL")
RULES = ("EXACT", "NTH", "CELL")
MAPPABLE_FORMATS = ("DOCX", "XLSX", "XLS")
_CELL_RE = re.compile(r"^(.+)!([A-Z]{1,3})([1-9]\d{0,6})$")


@dataclass(frozen=True)
class TemplateStatus:
    code: str      # READY | NOT_APPROVED | NO_MAPPINGS | FILE_PROBLEM | PROTECTED | PENDING_M5 | DISABLED | ARCHIVED
    text: str
    colour: str    # GREEN | YELLOW | RED | GREY


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class TemplateService:
    def __init__(self, db: Database, audit: AuditLogger, store: Path):
        self.db = db
        self.audit = audit
        self.store = store
        self._analysis_cache: dict[tuple[int, str], Analysis] = {}

    # ------------------------------------------------------------------ reading
    def get(self, template_id: int) -> sqlite3.Row:
        row = self.db.query_one("SELECT * FROM templates WHERE id = ?", (template_id,))
        if row is None:
            raise RecordError(f"Template {template_id} does not exist.")
        return row

    def version(self, version_id: int) -> sqlite3.Row:
        row = self.db.query_one("SELECT * FROM template_versions WHERE id = ?", (version_id,))
        if row is None:
            raise RecordError(f"Template version {version_id} does not exist.")
        return row

    def versions(self, template_id: int) -> list[sqlite3.Row]:
        return self.db.query("SELECT * FROM template_versions WHERE template_id = ? ORDER BY version DESC",
                             (template_id,))

    def latest_version(self, template_id: int) -> sqlite3.Row | None:
        return self.db.query_one("SELECT * FROM template_versions WHERE template_id = ? ORDER BY version DESC"
                                 " LIMIT 1", (template_id,))

    def list(self, text: str = "", state: str = "active", category: str | None = None) -> list[sqlite3.Row]:
        where = {"active": ["t.is_archived = 0"], "archived": ["t.is_archived = 1"], "all": []}[state]
        params: dict[str, Any] = {}
        if category:
            where.append("t.category = :cat")
            params["cat"] = category
        if text.strip():
            params["p"] = f"%{escape_like(text.strip())}%"
            where.append("(t.name LIKE :p ESCAPE '\\' OR t.category LIKE :p ESCAPE '\\' OR t.document_type"
                         " LIKE :p ESCAPE '\\' OR v.original_filename LIKE :p ESCAPE '\\')")
        sql = ("SELECT t.*, v.id AS version_id, v.version, v.original_filename, v.sha256, v.stored_path,"
               " v.imported_at, (SELECT COUNT(*) FROM template_mappings m WHERE m.template_version_id = v.id)"
               " AS mapping_count FROM templates t LEFT JOIN template_versions v ON v.id = (SELECT id FROM"
               " template_versions WHERE template_id = t.id ORDER BY version DESC LIMIT 1)")
        if where:
            sql += " WHERE " + " AND ".join(where)
        return self.db.query(sql + " ORDER BY t.category COLLATE NOCASE, t.name COLLATE NOCASE", params)

    def categories(self) -> list[str]:
        used = [r[0] for r in self.db.query("SELECT DISTINCT category FROM templates WHERE category IS NOT NULL")]
        return sorted(set(DEFAULT_CATEGORIES) | set(used), key=str.casefold)

    def stored_file(self, version: sqlite3.Row) -> Path:
        return self.store / version["stored_path"]

    # ---------------------------------------------------------------- integrity
    def verify_version(self, version: sqlite3.Row) -> str | None:
        """None when the stored original is intact, otherwise the problem."""
        path = self.stored_file(version)
        if not path.is_file():
            return f"The stored original {version['stored_path']} is missing."
        if path.stat().st_size != version["file_size"] or sha256_file(path) != version["sha256"]:
            return f"The stored original {version['stored_path']} has been changed (checksum mismatch)."
        return None

    def verify_all(self) -> list[tuple[sqlite3.Row, str]]:
        problems = []
        for v in self.db.query("SELECT * FROM template_versions ORDER BY id"):
            if err := self.verify_version(v):
                problems.append((v, err))
        if problems:
            with self.db.transaction() as conn:
                for v, err in problems:
                    self.audit.record(conn, AuditAction.TEMPLATE_INTEGRITY_FAILED, entity_type="template",
                                      entity_id=v["template_id"], details={"version": v["version"], "problem": err})
        return problems

    # ------------------------------------------------------------------ imports
    def _stage(self, src: Path) -> tuple[Path, str, int, str]:
        fmt = identify(src)
        incoming = self.store / ".incoming"
        incoming.mkdir(parents=True, exist_ok=True)
        tmp = incoming / f"{uuid.uuid4().hex}{src.suffix.lower()}"
        h = hashlib.sha256()
        with src.open("rb") as fin, tmp.open("xb") as fout:
            for chunk in iter(lambda: fin.read(1024 * 1024), b""):
                h.update(chunk)
                fout.write(chunk)
            fout.flush()
            os.fsync(fout.fileno())
        digest = h.hexdigest()
        if sha256_file(tmp) != digest:
            tmp.unlink(missing_ok=True)
            raise RecordError("The copied file does not match the source (checksum mismatch). Import aborted.")
        return tmp, digest, tmp.stat().st_size, fmt

    def _publish(self, conn: sqlite3.Connection, template_id: int, tmp: Path, digest: str, size: int,
                 src: Path, notes: str | None) -> tuple[int, int, Path]:
        version = conn.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM template_versions WHERE template_id = ?",
                               (template_id,)).fetchone()[0]
        rel = Path(f"T{template_id:05d}") / f"v{version:03d}_{digest[:12]}{src.suffix.lower()}"
        final = self.store / rel
        final.parent.mkdir(parents=True, exist_ok=True)
        if final.exists():
            raise RecordError(f"A stored file already exists at {rel}; refusing to overwrite it.")
        os.replace(tmp, final)
        os.chmod(final, 0o444)
        vid = conn.execute(
            "INSERT INTO template_versions (template_id, version, original_filename, stored_path, sha256,"
            " file_size, imported_by, imported_at, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (template_id, version, src.name, rel.as_posix(), digest, size, self.audit.actor, utc_now(), notes),
        ).lastrowid
        return vid, version, final

    def _duplicate_warnings(self, digest: str, name: str | None, exclude_template: int | None) -> list[str]:
        warnings = []
        for r in self.db.query("SELECT t.name, v.version FROM template_versions v JOIN templates t ON"
                               " t.id = v.template_id WHERE v.sha256 = ?", (digest,)):
            warnings.append(f"This exact file is already imported as '{r['name']}' version {r['version']}.")
        if name:
            for r in self.db.query("SELECT name FROM templates WHERE id IS NOT ?", (exclude_template,)):
                if r["name"].strip().casefold() == name.strip().casefold():
                    warnings.append(f"A template named '{r['name']}' already exists.")
        return warnings

    def import_file(self, src: Path, *, name: str | None = None, category: str | None = None,
                    document_type: str | None = None, protection_level: str = "STANDARD",
                    description: str | None = None, accept_warnings: bool = False) -> int:
        src = Path(src)
        name = (name or src.stem).strip()
        if protection_level not in PROTECTION_LEVELS:
            raise ValidationFailed({"protection_level": "Invalid protection level."})
        try:
            tmp, digest, size, fmt = self._stage(src)
        except FormatProblem as exc:
            raise ValidationFailed({"file": f"{src.name}: {exc}"}) from exc
        final = None
        try:
            warnings = self._duplicate_warnings(digest, name, None)
            if warnings and not accept_warnings:
                raise ConfirmationRequired(warnings)
            now = utc_now()
            with self.db.transaction() as conn:
                tid = conn.execute(
                    "INSERT INTO templates (name, category, document_type, file_format, protection_level,"
                    " description, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (name, (category or "").strip() or None, (document_type or "").strip() or None, fmt,
                     protection_level, (description or "").strip() or None, now, now)).lastrowid
                vid, _, final = self._publish(conn, tid, tmp, digest, size, src, None)
                self.audit.record(conn, AuditAction.TEMPLATE_IMPORTED, entity_type="template", entity_id=tid,
                                  details={"name": name, "file": src.name, "format": fmt, "sha256": digest,
                                           "version_id": vid, "protection_level": protection_level,
                                           "accepted_warnings": warnings or None})
            return tid
        except BaseException:
            _discard(final)
            raise
        finally:
            tmp.unlink(missing_ok=True)

    def add_version(self, template_id: int, src: Path, *, notes: str | None = None, copy_mappings: bool = True,
                    accept_warnings: bool = False) -> int:
        src = Path(src)
        tpl = self.get(template_id)
        if tpl["is_archived"]:
            raise RecordError("This template is archived. Restore it before adding a version.")
        try:
            tmp, digest, size, fmt = self._stage(src)
        except FormatProblem as exc:
            raise ValidationFailed({"file": f"{src.name}: {exc}"}) from exc
        final = None
        try:
            if fmt != tpl["file_format"]:
                raise ValidationFailed({"file": f"A new version must have the same format ({tpl['file_format']}); "
                                                f"this file is {fmt}. Import it as a new template instead."})
            warnings = self._duplicate_warnings(digest, None, template_id)
            if warnings and not accept_warnings:
                raise ConfirmationRequired(warnings)
            previous = self.latest_version(template_id)
            with self.db.transaction() as conn:
                vid, version, final = self._publish(conn, template_id, tmp, digest, size, src, notes)
                copied = 0
                if copy_mappings and previous is not None:
                    copied = conn.execute(
                        "INSERT INTO template_mappings (template_version_id, document_type, source_text, target_field,"
                        " location_scope, replacement_rule, rule_options_json, format_pattern, is_required,"
                        " validation_rule, expected_occurrences, is_protected, is_approved, created_at, updated_at)"
                        " SELECT ?, document_type, source_text, target_field, location_scope, replacement_rule,"
                        " rule_options_json, format_pattern, is_required, validation_rule, expected_occurrences,"
                        " is_protected, 0, ?, ? FROM template_mappings WHERE template_version_id = ? ORDER BY id",
                        (vid, utc_now(), utc_now(), previous["id"])).rowcount
                conn.execute("UPDATE templates SET updated_at = ? WHERE id = ?", (utc_now(), template_id))
                self.audit.record(conn, AuditAction.TEMPLATE_VERSION_ADDED, entity_type="template",
                                  entity_id=template_id,
                                  details={"version": version, "version_id": vid, "file": src.name, "sha256": digest,
                                           "mappings_copied_unapproved": copied, "notes": notes,
                                           "accepted_warnings": warnings or None})
            return vid
        except BaseException:
            _discard(final)
            raise
        finally:
            tmp.unlink(missing_ok=True)

    # ------------------------------------------------------------------ editing
    EDITABLE = ("name", "category", "document_type", "description", "protection_level")

    def update(self, template_id: int, data: dict[str, Any], *, accept_warnings: bool = False) -> list[str]:
        tpl = self.get(template_id)
        if tpl["is_archived"]:
            raise RecordError("This template is archived. Restore it before editing.")
        unknown = set(data) - set(self.EDITABLE)
        if unknown:
            raise RecordError(f"Unknown field(s): {', '.join(sorted(unknown))}")
        clean = {k: (str(v).strip() or None) if v is not None else None for k, v in data.items()}
        if "name" in clean and not clean["name"]:
            raise ValidationFailed({"name": "Template name is required."})
        if "protection_level" in clean and clean["protection_level"] not in PROTECTION_LEVELS:
            raise ValidationFailed({"protection_level": "Invalid protection level."})
        changes = {k: {"old": tpl[k], "new": v} for k, v in clean.items() if tpl[k] != v}
        if not changes:
            return []
        if "name" in changes:
            warnings = self._duplicate_warnings("-", clean["name"], template_id)
            if warnings and not accept_warnings:
                raise ConfirmationRequired(warnings)
        with self.db.transaction() as conn:
            sets = ", ".join(f"{k} = :{k}" for k in changes)
            conn.execute(f"UPDATE templates SET {sets}, updated_at = :now WHERE id = :id",
                         {k: clean[k] for k in changes} | {"now": utc_now(), "id": template_id})
            self.audit.record(conn, AuditAction.TEMPLATE_MODIFIED, entity_type="template", entity_id=template_id,
                              details={"changes": changes})
        return list(changes)

    def set_enabled(self, template_id: int, enabled: bool) -> None:
        tpl = self.get(template_id)
        if bool(tpl["is_enabled"]) == enabled:
            return
        if tpl["is_archived"] and enabled:
            raise RecordError("Restore the template before enabling it.")
        with self.db.transaction() as conn:
            conn.execute("UPDATE templates SET is_enabled = ?, updated_at = ? WHERE id = ?",
                         (int(enabled), utc_now(), template_id))
            self.audit.record(conn, AuditAction.TEMPLATE_MODIFIED, entity_type="template", entity_id=template_id,
                              details={"changes": {"is_enabled": {"old": tpl["is_enabled"], "new": int(enabled)}}})

    def set_archived(self, template_id: int, archived: bool) -> None:
        tpl = self.get(template_id)
        if bool(tpl["is_archived"]) == archived:
            return
        with self.db.transaction() as conn:
            conn.execute("UPDATE templates SET is_archived = ?, is_enabled = CASE WHEN ? THEN 0 ELSE is_enabled END,"
                         " updated_at = ? WHERE id = ?", (int(archived), int(archived), utc_now(), template_id))
            self.audit.record(conn, AuditAction.TEMPLATE_ARCHIVED if archived else AuditAction.TEMPLATE_RESTORED,
                              entity_type="template", entity_id=template_id)

    # ----------------------------------------------------------------- analysis
    def known_values(self) -> list[tuple[str, str, str]]:
        out = []
        for r in self.db.query("SELECT name, previous_name, imo_number, mmsi_number, call_sign FROM vessels"):
            for col, key in (("name", "vessel.name"), ("previous_name", "vessel.previous_name"),
                             ("imo_number", "vessel.imo_number"), ("mmsi_number", "vessel.mmsi_number"),
                             ("call_sign", "vessel.call_sign")):
                if r[col]:
                    out.append((r[col], key, f"the {col.replace('_', ' ')} of vessel '{r['name']}'"))
        for r in self.db.query("SELECT rotation_number, port_call_reference FROM voyages"):
            for col, key in (("rotation_number", "voyage.rotation_number"),
                             ("port_call_reference", "voyage.port_call_reference")):
                if r[col]:
                    out.append((r[col], key, f"a voyage {col.replace('_', ' ')}"))
        for r in self.db.query("SELECT name, gst_number, cin_number FROM agencies"):
            for col, key in (("name", "agency.name"), ("gst_number", "agency.gst_number"),
                             ("cin_number", "agency.cin_number")):
                if r[col]:
                    out.append((r[col], key, f"the {col.replace('_', ' ')} of agency '{r['name']}'"))
        return out

    def analysis(self, version_id: int, *, refresh: bool = False) -> Analysis:
        version = self.version(version_id)
        key = (version_id, version["sha256"])
        if refresh or key not in self._analysis_cache:
            tpl = self.get(version["template_id"])
            if problem := self.verify_version(version):
                a = Analysis(tpl["file_format"], False)
                a.add("BLOCKING", "ORIGINAL_PROBLEM", problem)
            else:
                a = analyze(self.stored_file(version), tpl["file_format"], self.known_values())
            self._analysis_cache[key] = a
        return self._analysis_cache[key]

    def working_copy(self, version_id: int, folder: Path) -> Path:
        """A writable copy for viewing in Word/Excel; the stored original is never opened directly."""
        version = self.version(version_id)
        tpl = self.get(version["template_id"])
        folder.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^\w.-]+", "_", tpl["name"])[:60]
        dest = folder / f"{safe}_v{version['version']}_{uuid.uuid4().hex[:6]}{Path(version['stored_path']).suffix}"
        shutil.copyfile(self.stored_file(version), dest)
        return dest

    # ------------------------------------------------------------------- status
    def status(self, row: sqlite3.Row, mappings: "MappingService") -> TemplateStatus:
        if row["is_archived"]:
            return TemplateStatus("ARCHIVED", "Archived", "GREY")
        if row["version_id"] is None:
            return TemplateStatus("FILE_PROBLEM", "No file version", "RED")
        if not (self.store / row["stored_path"]).is_file():
            return TemplateStatus("FILE_PROBLEM", "Original file missing", "RED")
        if row["protection_level"] == "PROTECTED_OFFICIAL":
            return TemplateStatus("PROTECTED", "Protected – never modified", "GREY")
        if row["file_format"] not in MAPPABLE_FORMATS:
            return TemplateStatus("PENDING_M5", f"{row['file_format']} support arrives in Milestone 5", "GREY")
        if row["mapping_count"] == 0:
            return TemplateStatus("NO_MAPPINGS", "Needs field mappings", "YELLOW")
        state = mappings.approval_state(row["version_id"])
        if state != "APPROVED":
            return TemplateStatus("NOT_APPROVED", "Mappings awaiting approval", "YELLOW")
        if not row["is_enabled"]:
            return TemplateStatus("DISABLED", "Approved, but disabled", "GREY")
        return TemplateStatus("READY", "Ready", "GREEN")


def _discard(path: Path | None) -> None:
    if path is not None and path.exists():
        os.chmod(path, 0o644)
        path.unlink()


class MappingService:
    FIELDS = ("source_text", "target_field", "location_scope", "replacement_rule", "occurrence", "format_pattern",
              "is_required", "is_protected")

    def __init__(self, db: Database, audit: AuditLogger, templates: TemplateService):
        self.db = db
        self.audit = audit
        self.templates = templates

    def list(self, version_id: int) -> list[sqlite3.Row]:
        return self.db.query("SELECT * FROM template_mappings WHERE template_version_id = ? ORDER BY id",
                             (version_id,))

    def get(self, mapping_id: int) -> sqlite3.Row:
        row = self.db.query_one("SELECT * FROM template_mappings WHERE id = ?", (mapping_id,))
        if row is None:
            raise RecordError(f"Mapping {mapping_id} does not exist.")
        return row

    @staticmethod
    def as_data(row: sqlite3.Row) -> dict[str, Any]:
        opts = json.loads(row["rule_options_json"] or "{}")
        return {"source_text": row["source_text"], "target_field": row["target_field"],
                "location_scope": row["location_scope"], "replacement_rule": row["replacement_rule"],
                "occurrence": opts.get("occurrence"), "format_pattern": row["format_pattern"],
                "is_required": bool(row["is_required"]), "is_protected": bool(row["is_protected"])}

    # ---------------------------------------------------------------- approval
    def mapping_set_hash(self, version_id: int) -> str:
        version = self.templates.version(version_id)
        rows = [[r["source_text"], r["target_field"], r["location_scope"], r["replacement_rule"],
                 r["rule_options_json"], r["format_pattern"], r["is_required"], r["expected_occurrences"],
                 r["is_protected"]] for r in self.list(version_id)]
        payload = json.dumps([version["sha256"], rows], ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def latest_decision(self, version_id: int) -> sqlite3.Row | None:
        return self.db.query_one("SELECT * FROM mapping_approvals WHERE template_version_id = ?"
                                 " ORDER BY id DESC LIMIT 1", (version_id,))

    def approval_state(self, version_id: int) -> str:
        """APPROVED, NOT_APPROVED, or STALE (approved hash no longer matches the mappings)."""
        d = self.latest_decision(version_id)
        if d is None or d["decision"] != "APPROVED":
            return "NOT_APPROVED"
        return "APPROVED" if d["mapping_set_sha256"] == self.mapping_set_hash(version_id) else "STALE"

    def decisions(self, version_id: int) -> list[sqlite3.Row]:
        return self.db.query("SELECT * FROM mapping_approvals WHERE template_version_id = ? ORDER BY id DESC",
                             (version_id,))

    # -------------------------------------------------------------- validation
    def _context(self, version_id: int) -> tuple[sqlite3.Row, sqlite3.Row, Analysis]:
        version = self.templates.version(version_id)
        tpl = self.templates.get(version["template_id"])
        return version, tpl, self.templates.analysis(version_id)

    def validate(self, version_id: int, data: dict[str, Any], mapping_id: int | None = None
                 ) -> tuple[dict[str, Any], dict[str, str], list[str]]:
        unknown = set(data) - set(self.FIELDS)
        if unknown:
            raise RecordError(f"Unknown field(s): {', '.join(sorted(unknown))}")
        version, tpl, analysis = self._context(version_id)
        if tpl["is_archived"]:
            raise RecordError("This template is archived. Restore it before changing mappings.")
        latest = self.templates.latest_version(tpl["id"])
        if latest["id"] != version_id:
            raise RecordError(f"Only the latest version (v{latest['version']}) of a template can be mapped.")
        if tpl["file_format"] not in MAPPABLE_FORMATS:
            raise RecordError(f"{tpl['file_format']} templates cannot be mapped yet (Milestone 5).")
        if not analysis.supported:
            raise RecordError("This template cannot be mapped: " + "; ".join(f.message for f in analysis.blocking))
        is_sheet = tpl["file_format"] in ("XLSX", "XLS")
        protected = bool(data.get("is_protected"))
        errors: dict[str, str] = {}
        warnings: list[str] = []
        if tpl["protection_level"] == "PROTECTED_OFFICIAL" and not protected:
            raise RecordError("This template is a protected official document; only protected-text checks "
                              "can be added, never replacements.")
        source = data.get("source_text") or ""
        rule = data.get("replacement_rule") or ("CELL" if is_sheet and _CELL_RE.match(source) else "EXACT")
        scope = (data.get("location_scope") or "ANY").strip()
        target = (data.get("target_field") or None) if not protected else None
        fmt = data.get("format_pattern") or AS_ENTERED
        occurrence = data.get("occurrence")
        options: dict[str, Any] = {}
        expected = 0

        if not source.strip():
            errors["source_text"] = "Enter the exact text (or cell) in the template to be replaced."
        if rule not in RULES:
            errors["replacement_rule"] = "Invalid replacement rule."
        if protected and rule == "CELL":
            errors["replacement_rule"] = "Protected text is checked by its exact text, not by cell."
        if not protected:
            spec = lookup(target) if target else None
            if spec is None:
                errors["target_field"] = "Choose the data field that supplies the value."
            elif fmt not in formats_for(spec.kind):
                errors["format_pattern"] = "This format is not valid for the selected field."
        else:
            fmt = None

        if rule == "CELL" and not errors.get("source_text"):
            if not is_sheet:
                errors["replacement_rule"] = "Whole-cell replacement is only available for Excel templates."
            elif problem := self._cell_problem(analysis, source):
                errors["source_text"] = problem
            scope, expected = source, 1
        elif not errors.get("source_text") and "replacement_rule" not in errors:
            if is_sheet:
                if scope != "ANY" and scope not in analysis.sheets and not (
                        _CELL_RE.match(scope) and scope.split("!", 1)[0] in analysis.sheets):
                    errors["location_scope"] = "Scope must be ANY, a sheet name, or a cell such as Sheet1!B4."
            elif scope not in WORD_SCOPES:
                errors["location_scope"] = f"Scope must be one of: {', '.join(WORD_SCOPES)}."
            if "location_scope" not in errors:
                occ = analysis.occurrences(source, scope)
                if any(i.kind == "formula" for i, _ in occ):
                    errors["source_text"] = "This text occurs inside a formula. Formulas are never changed."
                elif not occ:
                    errors["source_text"] = f"'{source}' does not occur in the template (scope {scope})."
                elif rule == "NTH":
                    try:
                        n = int(occurrence)
                    except (TypeError, ValueError):
                        n = 0
                    if not 1 <= n <= len(occ):
                        errors["occurrence"] = f"Occurrence must be between 1 and {len(occ)}."
                    else:
                        options["occurrence"] = n
                        expected = 1
                else:
                    expected = len(occ)
                    if expected > 1 and not protected:
                        warnings.append(f"'{source}' occurs {expected} times in scope {scope}; all {expected} "
                                        "occurrences will be replaced with the same value.")
        clean = {"source_text": source, "target_field": target, "location_scope": scope, "replacement_rule": rule,
                 "rule_options_json": json.dumps(options) if options else None, "format_pattern": fmt,
                 "is_required": int(bool(data.get("is_required", True))), "is_protected": int(protected),
                 "expected_occurrences": expected}
        if not errors:
            self._conflicts(version_id, clean, mapping_id, errors, warnings)
        return clean, errors, warnings

    @staticmethod
    def _cell_problem(analysis: Analysis, ref: str) -> str | None:
        from openpyxl.utils.cell import range_boundaries

        m = _CELL_RE.match(ref)
        if not m:
            return "Enter the cell as Sheet!Cell, for example Arrival!B4."
        sheet = m.group(1)
        if sheet not in analysis.sheets:
            return f"Sheet '{sheet}' does not exist in the template."
        coord = m.group(2) + m.group(3)
        info = analysis.sheets[sheet]
        if coord in info.get("formula_cells", []):
            return f"{ref} contains a formula. Formulas are never overwritten."
        from openpyxl.utils.cell import column_index_from_string
        col, row = column_index_from_string(m.group(2)), int(m.group(3))
        for rng in info.get("merged", []):
            c1, r1, c2, r2 = range_boundaries(rng)
            if c1 <= col <= c2 and r1 <= row <= r2 and (col, row) != (c1, r1):
                return f"{ref} is inside the merged range {rng}; use its top-left cell."
        return None

    def _conflicts(self, version_id, clean, mapping_id, errors, warnings) -> None:
        def scopes_overlap(a, b):
            return a == b or "ANY" in (a, b) or a.split("!", 1)[0] == b or b.split("!", 1)[0] == a

        for other in self.list(version_id):
            if other["id"] == mapping_id or not scopes_overlap(other["location_scope"], clean["location_scope"]):
                continue
            o_text, text = other["source_text"], clean["source_text"]
            label = f"mapping #{other['id']} ('{o_text}')"
            if clean["replacement_rule"] == "CELL" or other["replacement_rule"] == "CELL":
                if clean["replacement_rule"] == other["replacement_rule"] == "CELL" and o_text == text:
                    errors["source_text"] = f"Cell {text} is already mapped by {label}."
                continue
            if o_text == text:
                same_nth = (clean["replacement_rule"] == other["replacement_rule"] == "NTH"
                            and clean["rule_options_json"] != other["rule_options_json"])
                if not same_nth:
                    errors["source_text"] = f"'{text}' is already used by {label}."
            elif o_text in text or text in o_text:
                if other["is_protected"] or clean["is_protected"]:
                    errors["source_text"] = f"'{text}' overlaps with protected text in {label}."
                else:
                    warnings.append(f"'{text}' overlaps with {label}. Check that both replacements are intended.")

    # ----------------------------------------------------------------- writes
    def _invalidate(self, conn: sqlite3.Connection, version_id: int, reason: str) -> bool:
        was_approved = self.approval_state(version_id) == "APPROVED"
        conn.execute("UPDATE template_mappings SET is_approved = 0 WHERE template_version_id = ?", (version_id,))
        if was_approved:
            conn.execute(
                "INSERT INTO mapping_approvals (template_version_id, decision, mapping_set_sha256, mapping_count,"
                " decided_by, decided_at, notes) VALUES (?, 'REVOKED', ?, ?, ?, ?, ?)",
                (version_id, self.mapping_set_hash(version_id), len(self.list(version_id)), self.audit.actor,
                 utc_now(), reason))
        return was_approved

    def create(self, version_id: int, data: dict[str, Any], *, accept_warnings: bool = False) -> int:
        clean, errors, warnings = self.validate(version_id, data)
        _raise(errors, warnings, accept_warnings)
        now = utc_now()
        with self.db.transaction() as conn:
            revoked = self._invalidate(conn, version_id, "Automatically revoked: a mapping was added.")
            mid = conn.execute(
                "INSERT INTO template_mappings (template_version_id, source_text, target_field, location_scope,"
                " replacement_rule, rule_options_json, format_pattern, is_required, expected_occurrences,"
                " is_protected, is_approved, created_at, updated_at) VALUES (:v, :source_text, :target_field,"
                " :location_scope, :replacement_rule, :rule_options_json, :format_pattern, :is_required,"
                " :expected_occurrences, :is_protected, 0, :now, :now)", clean | {"v": version_id, "now": now},
            ).lastrowid
            self.audit.record(conn, AuditAction.MAPPING_CREATED, entity_type="template_version",
                              entity_id=version_id, details={"mapping_id": mid, **clean, "approval_revoked": revoked,
                                                             "accepted_warnings": warnings or None})
        return mid

    def update(self, mapping_id: int, data: dict[str, Any], *, accept_warnings: bool = False) -> list[str]:
        row = self.get(mapping_id)
        version_id = row["template_version_id"]
        clean, errors, warnings = self.validate(version_id, self.as_data(row) | data, mapping_id)
        changes = {k: {"old": row[k], "new": v} for k, v in clean.items() if row[k] != v}
        if not changes:
            return []
        _raise(errors, warnings, accept_warnings)
        with self.db.transaction() as conn:
            revoked = self._invalidate(conn, version_id, "Automatically revoked: a mapping was changed.")
            sets = ", ".join(f"{k} = :{k}" for k in changes)
            conn.execute(f"UPDATE template_mappings SET {sets}, updated_at = :now WHERE id = :id",
                         {k: clean[k] for k in changes} | {"now": utc_now(), "id": mapping_id})
            self.audit.record(conn, AuditAction.MAPPING_MODIFIED, entity_type="template_version",
                              entity_id=version_id, details={"mapping_id": mapping_id, "changes": changes,
                                                             "approval_revoked": revoked,
                                                             "accepted_warnings": warnings or None})
        return list(changes)

    def remove(self, mapping_id: int) -> None:
        row = self.get(mapping_id)
        version_id = row["template_version_id"]
        tpl = self.templates.get(self.templates.version(version_id)["template_id"])
        if tpl["is_archived"]:
            raise RecordError("This template is archived. Restore it before changing mappings.")
        with self.db.transaction() as conn:
            revoked = self._invalidate(conn, version_id, "Automatically revoked: a mapping was removed.")
            conn.execute("DELETE FROM template_mappings WHERE id = ?", (mapping_id,))
            self.audit.record(conn, AuditAction.MAPPING_REMOVED, entity_type="template_version",
                              entity_id=version_id, details={"mapping": dict(row), "approval_revoked": revoked})

    def check(self, version_id: int) -> dict[int, str]:
        """Re-validate every mapping against the current analysis. Returns {mapping_id: problem}."""
        version, tpl, analysis = self._context(version_id)
        problems: dict[int, str] = {}
        if not analysis.supported:
            return {r["id"]: "Template cannot be analysed." for r in self.list(version_id)}
        for r in self.list(version_id):
            if r["replacement_rule"] == "CELL":
                if p := self._cell_problem(analysis, r["source_text"]):
                    problems[r["id"]] = p
                continue
            occ = analysis.occurrences(r["source_text"], r["location_scope"])
            if any(i.kind == "formula" for i, _ in occ):
                problems[r["id"]] = "Text occurs inside a formula."
            elif r["replacement_rule"] == "NTH":
                n = json.loads(r["rule_options_json"] or "{}").get("occurrence", 0)
                if n > len(occ):
                    problems[r["id"]] = f"Occurrence {n} requested but only {len(occ)} found."
            elif len(occ) != r["expected_occurrences"]:
                problems[r["id"]] = (f"Expected {r['expected_occurrences']} occurrence(s), found {len(occ)}. "
                                     "Edit and re-save the mapping after checking the template.")
            if not r["is_protected"] and lookup(r["target_field"] or "") is None:
                problems[r["id"]] = f"Unknown target field '{r['target_field']}'."
        return problems

    def approval_blockers(self, version_id: int) -> list[str]:
        version, tpl, analysis = self._context(version_id)
        out = []
        if tpl["is_archived"]:
            out.append("The template is archived.")
        if tpl["protection_level"] == "PROTECTED_OFFICIAL":
            out.append("Protected official documents are never modified, so they have no replacement mappings.")
        latest = self.templates.latest_version(tpl["id"])
        if latest["id"] != version_id:
            out.append(f"Only the latest version (v{latest['version']}) can be approved.")
        if problem := self.templates.verify_version(version):
            out.append(problem)
        out += [f"{f.message}" for f in analysis.blocking]
        rows = self.list(version_id)
        if not any(not r["is_protected"] for r in rows):
            out.append("There are no replacement mappings to approve.")
        out += [f"Mapping #{mid}: {p}" for mid, p in self.check(version_id).items()]
        return out

    def approve(self, version_id: int, notes: str | None = None) -> None:
        if blockers := self.approval_blockers(version_id):
            raise RecordError("The mappings cannot be approved:\n" + "\n".join(f"• {b}" for b in blockers))
        digest = self.mapping_set_hash(version_id)
        count = len(self.list(version_id))
        now = utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO mapping_approvals (template_version_id, decision, mapping_set_sha256, mapping_count,"
                " decided_by, decided_at, notes) VALUES (?, 'APPROVED', ?, ?, ?, ?, ?)",
                (version_id, digest, count, self.audit.actor, now, notes))
            conn.execute("UPDATE template_mappings SET is_approved = 1, approved_by = ?, approved_at = ?"
                         " WHERE template_version_id = ?", (self.audit.actor, now, version_id))
            self.audit.record(conn, AuditAction.MAPPINGS_APPROVED, entity_type="template_version",
                              entity_id=version_id, details={"mapping_set_sha256": digest, "mapping_count": count,
                                                             "notes": notes})

    def revoke(self, version_id: int, reason: str) -> None:
        if not (reason or "").strip():
            raise ValidationFailed({"reason": "Enter a reason for revoking the approval."})
        if self.approval_state(version_id) == "NOT_APPROVED":
            raise RecordError("The mappings are not approved.")
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO mapping_approvals (template_version_id, decision, mapping_set_sha256, mapping_count,"
                " decided_by, decided_at, notes) VALUES (?, 'REVOKED', ?, ?, ?, ?, ?)",
                (version_id, self.mapping_set_hash(version_id), len(self.list(version_id)), self.audit.actor,
                 utc_now(), reason.strip()))
            conn.execute("UPDATE template_mappings SET is_approved = 0 WHERE template_version_id = ?", (version_id,))
            self.audit.record(conn, AuditAction.MAPPINGS_REVOKED, entity_type="template_version",
                              entity_id=version_id, details={"reason": reason.strip()})


def _raise(errors: dict, warnings: list, accept_warnings: bool) -> None:
    if errors:
        raise ValidationFailed(errors, warnings)
    if warnings and not accept_warnings:
        raise ConfirmationRequired(warnings)
