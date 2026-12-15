"""Consistent online SQLite backups with integrity verification and retention."""

from __future__ import annotations

import logging
import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from shipdocs.db import Database, DatabaseError
from shipdocs.services.audit import AuditAction, AuditLogger
from shipdocs.timeutil import utc_compact

log = logging.getLogger(__name__)

_NAME_RE = re.compile(r"^shipdocs_\d{8}T\d{6}Z_[a-z0-9-]+(_\d+)?\.sqlite3$")


class BackupError(DatabaseError):
    pass


@dataclass(frozen=True)
class BackupInfo:
    path: Path
    size: int


class BackupService:
    def __init__(self, db: Database, backup_dir: Path, audit: AuditLogger):
        self.db = db
        self.backup_dir = Path(backup_dir)
        self.audit = audit

    def create(self, reason: str = "manual", *, record_audit: bool = True) -> BackupInfo:
        reason = re.sub(r"[^a-z0-9-]+", "-", reason.lower()).strip("-") or "manual"
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        target, partial = self._reserve(f"shipdocs_{utc_compact()}_{reason}")
        try:
            dst = sqlite3.connect(partial)
            try:
                self.db.conn.backup(dst)
                result = dst.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                dst.close()
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        if result != "ok":
            bad = target.with_name(target.name + ".corrupt")
            partial.rename(bad)
            raise BackupError(f"Backup failed integrity check ({result}); kept as {bad.name}")
        try:
            os.link(partial, target)  # unlike rename, never replaces an existing backup
            partial.unlink()
        except FileExistsError:
            raise BackupError(f"Backup name {target.name} was taken concurrently; kept as {partial.name}")
        except OSError:
            # Volumes without hard links (exFAT, FAT32, some network shares): re-check, then rename.
            if target.exists():
                raise BackupError(f"Backup name {target.name} was taken concurrently; kept as {partial.name}")
            partial.rename(target)
        info = BackupInfo(target, target.stat().st_size)
        log.info("Database backup created: %s", target)
        if record_audit:
            with self.db.transaction() as conn:
                self.audit.record(conn, AuditAction.BACKUP_CREATED, entity_type="backup",
                                  details={"file": target.name, "reason": reason,
                                           "size_bytes": info.size})
        return info

    def list_backups(self) -> list[BackupInfo]:
        if not self.backup_dir.exists():
            return []
        files = [p for p in self.backup_dir.iterdir() if p.is_file() and _NAME_RE.match(p.name)]
        return [BackupInfo(p, p.stat().st_size) for p in sorted(files, key=lambda p: p.name)]

    def latest(self) -> BackupInfo | None:
        backups = self.list_backups()
        return backups[-1] if backups else None

    def prune(self, keep: int) -> list[Path]:
        """Delete the oldest application-created backups beyond ``keep``."""
        if keep < 1:
            raise BackupError("Must keep at least one backup")
        removed = []
        for info in self.list_backups()[:-keep]:
            info.path.unlink()
            removed.append(info.path)
        return removed

    def _reserve(self, stem: str) -> tuple[Path, Path]:
        """Pick an unused backup name and atomically create its staging file.

        The copy is written to ``<name>.partial``, which list_backups() ignores, so only a
        verified copy ever carries a backup name. Exclusive creation of the staging file
        keeps concurrent instances from sharing it.
        """
        n = 0
        while True:
            target = self.backup_dir / (f"{stem}.sqlite3" if n == 0 else f"{stem}_{n}.sqlite3")
            partial = target.with_name(target.name + ".partial")
            n += 1
            if target.exists():
                continue
            try:
                partial.open("x").close()
            except FileExistsError:
                continue
            return target, partial
