"""Shared fixtures. All data here is fictitious dummy data - never real vessel data."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from shipdocs.app import build_context  # noqa: E402
from shipdocs.config import AppPaths  # noqa: E402
from shipdocs.timeutil import utc_now  # noqa: E402

DUMMY_VESSEL = {
    "name": "MV TEST OCEAN",
    "imo_number": "9999990",
    "mmsi_number": "999000001",
    "call_sign": "XTST1",
    "flag": "Testland",
    "vessel_type": "Bulk Carrier",
    "grt": "32456.70",
}


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIPDOCS_HOME", str(tmp_path / "home"))
    return AppPaths(tmp_path / "home")


@pytest.fixture
def ctx(paths):
    context = build_context(paths, actor="test-user")
    yield context
    context.close()


def insert_vessel(db, **overrides):
    data = {**DUMMY_VESSEL, **overrides}
    now = utc_now()
    data.setdefault("created_at", now)
    data.setdefault("updated_at", now)
    cols = ", ".join(data)
    marks = ", ".join(f":{k}" for k in data)
    with db.transaction() as conn:
        return conn.execute(f"INSERT INTO vessels ({cols}) VALUES ({marks})", data).lastrowid
