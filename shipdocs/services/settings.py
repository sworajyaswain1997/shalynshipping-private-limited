"""Typed application settings stored in the application_settings table."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shipdocs.config import AppPaths
from shipdocs.db import Database
from shipdocs.services.audit import AuditAction, AuditLogger
from shipdocs.timeutil import utc_now


class SettingsError(ValueError):
    pass


def _parse_bool(raw: str) -> bool:
    if raw in ("1", "true"):
        return True
    if raw in ("0", "false"):
        return False
    raise SettingsError(f"Invalid boolean value: {raw!r}")


def _dump_bool(value: Any) -> str:
    if not isinstance(value, bool):
        raise SettingsError("Expected True or False")
    return "1" if value else "0"


def _parse_retention(raw: str) -> int:
    try:
        value = int(raw)
    except ValueError:
        raise SettingsError(f"Backup retention must be a whole number, got {raw!r}") from None
    if not 1 <= value <= 365:
        raise SettingsError("Backup retention must be between 1 and 365")
    return value


def _dump_retention(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SettingsError("Backup retention must be a whole number")
    return str(_parse_retention(str(value)))


def _dump_path(value: Any) -> str:
    text = str(value).strip() if value is not None else ""
    if text and not Path(text).expanduser().is_absolute():
        raise SettingsError(f"Path must be absolute: {text!r}")
    return text


def _dump_text(value: Any) -> str:
    return "" if value is None else str(value).strip()


@dataclass(frozen=True)
class SettingDef:
    key: str
    label: str
    default: Callable[[AppPaths], str]
    parse: Callable[[str], Any]
    dump: Callable[[Any], str]


SETTINGS: dict[str, SettingDef] = {
    d.key: d for d in (
        SettingDef("output_root", "Generated documents folder",
                   lambda p: str(p.default_output), str, _dump_path),
        SettingDef("libreoffice_path", "LibreOffice executable (soffice)",
                   lambda p: "", str, _dump_path),
        SettingDef("backup_retention_count", "Database backups to keep",
                   lambda p: "30", _parse_retention, _dump_retention),
        SettingDef("auto_backup_on_startup", "Back up database on startup",
                   lambda p: "1", _parse_bool, _dump_bool),
        SettingDef("operator_display_name", "Operator display name",
                   lambda p: "", str, _dump_text),
    )
}


class SettingsService:
    def __init__(self, db: Database, paths: AppPaths, audit: AuditLogger):
        self.db = db
        self.paths = paths
        self.audit = audit

    def get(self, key: str) -> Any:
        return self._def(key).parse(self._raw(key))

    def _raw(self, key: str) -> str:
        row = self.db.query_one("SELECT value FROM application_settings WHERE key = ?", (key,))
        return row["value"] if row is not None else self._def(key).default(self.paths)

    def set_many(self, values: dict[str, Any]) -> list[str]:
        """Validate all values first, then store them atomically. Returns changed keys."""
        dumped = {k: self._def(k).dump(v) for k, v in values.items()}
        changed: dict[str, dict[str, str]] = {}
        with self.db.transaction() as conn:
            for key, new in dumped.items():
                old = self._raw(key)
                if old == new:
                    continue
                conn.execute(
                    "INSERT INTO application_settings (key, value, updated_at, updated_by)"
                    " VALUES (?, ?, ?, ?) ON CONFLICT(key) DO UPDATE SET"
                    " value = excluded.value, updated_at = excluded.updated_at,"
                    " updated_by = excluded.updated_by",
                    (key, new, utc_now(), self.audit.actor),
                )
                changed[key] = {"old": old, "new": new}
            if changed:
                self.audit.record(conn, AuditAction.SETTINGS_CHANGED,
                                  entity_type="application_settings", details=changed)
        return list(changed)

    def set(self, key: str, value: Any) -> bool:
        return bool(self.set_many({key: value}))

    @staticmethod
    def _def(key: str) -> SettingDef:
        try:
            return SETTINGS[key]
        except KeyError:
            raise SettingsError(f"Unknown setting: {key}") from None
