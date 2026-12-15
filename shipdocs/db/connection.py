"""SQLite access: connection setup, explicit transactions and schema migrations."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from shipdocs.db.migrations import MIGRATIONS, Migration
from shipdocs.timeutil import utc_now

log = logging.getLogger(__name__)


class DatabaseError(Exception):
    pass


class MigrationError(DatabaseError):
    pass


_BOOTSTRAP = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    checksum    TEXT NOT NULL,
    applied_at  TEXT NOT NULL
);
"""


class Database:
    """One connection per Database object; the desktop app is single-process.

    Transactions are explicit: the connection runs in autocommit mode and every
    write must go through :meth:`transaction`, which issues BEGIN IMMEDIATE and
    commits or rolls back as a unit.
    """

    def __init__(self, path: Path, migrations: tuple[Migration, ...] = MIGRATIONS):
        self.path = Path(path)
        self._migrations = migrations
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, autocommit=True)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA synchronous = FULL")
        self.conn.execute("PRAGMA busy_timeout = 5000")
        if self.conn.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise DatabaseError("SQLite foreign key enforcement could not be enabled")

    def close(self) -> None:
        self.conn.close()

    # ----------------------------------------------------------------- transactions
    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        if self.conn.in_transaction:
            raise DatabaseError("Nested transactions are not supported")
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield self.conn
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        else:
            self.conn.execute("COMMIT")

    def query(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, params).fetchall()

    def query_one(self, sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
        return self.conn.execute(sql, params).fetchone()

    # ------------------------------------------------------------------- migrations
    def schema_version(self) -> int:
        if not self._table_exists("schema_migrations"):
            return 0
        row = self.conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
        return row[0] or 0

    def pending_migrations(self) -> list[Migration]:
        self._verify_applied_migrations()
        current = self.schema_version()
        return [m for m in self._migrations if m.version > current]

    def migrate(self, before_apply: Callable[[list[Migration]], None] | None = None) -> list[int]:
        """Apply pending migrations, each in its own transaction.

        ``before_apply`` runs once (e.g. to take a backup) only if there is work to do.
        """
        self.conn.executescript(_BOOTSTRAP)
        pending = self.pending_migrations()
        if not pending:
            return []
        if before_apply is not None:
            before_apply(pending)
        applied = []
        for m in pending:
            log.info("Applying migration %s (%s)", m.version, m.name)
            try:
                self.conn.executescript(f"BEGIN IMMEDIATE;\n{m.sql}\n")
                self.conn.execute(
                    "INSERT INTO schema_migrations (version, name, checksum, applied_at)"
                    " VALUES (?, ?, ?, ?)",
                    (m.version, m.name, m.checksum, utc_now()),
                )
                self.conn.execute("COMMIT")
            except sqlite3.Error as exc:
                if self.conn.in_transaction:
                    self.conn.execute("ROLLBACK")
                raise MigrationError(f"Migration {m.version} ({m.name}) failed: {exc}") from exc
            applied.append(m.version)
        return applied

    def _verify_applied_migrations(self) -> None:
        if not self._table_exists("schema_migrations"):
            return
        known = {m.version: m for m in self._migrations}
        for row in self.conn.execute("SELECT version, name, checksum FROM schema_migrations"):
            m = known.get(row["version"])
            if m is None:
                raise MigrationError(
                    f"Database schema version {row['version']} is newer than this application "
                    "supports. Use a newer version of ShipDocs."
                )
            if m.checksum != row["checksum"]:
                raise MigrationError(
                    f"Migration {m.version} ({m.name}) does not match the version recorded in "
                    "the database. Refusing to start to protect data integrity."
                )

    def _table_exists(self, name: str) -> bool:
        return (
            self.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
            ).fetchone()
            is not None
        )

    def integrity_check(self) -> str:
        return self.conn.execute("PRAGMA integrity_check").fetchone()[0]

    def foreign_key_violations(self) -> list[tuple]:
        return [tuple(r) for r in self.conn.execute("PRAGMA foreign_key_check")]
