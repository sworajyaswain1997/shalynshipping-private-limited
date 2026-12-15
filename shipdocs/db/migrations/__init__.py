"""Ordered, append-only list of schema migrations.

Never edit a migration once released: applied migrations are checksummed and the
application refuses to start if a recorded checksum no longer matches.
Add new migrations as new modules with the next version number.
"""

from dataclasses import dataclass
from hashlib import sha256

from shipdocs.db.migrations import m0001_initial, m0002_records, m0003_templates


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str

    @property
    def checksum(self) -> str:
        return sha256(self.sql.encode("utf-8")).hexdigest()


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "initial_schema", m0001_initial.SQL),
    Migration(2, "records", m0002_records.SQL),
    Migration(3, "templates", m0003_templates.SQL),
)
