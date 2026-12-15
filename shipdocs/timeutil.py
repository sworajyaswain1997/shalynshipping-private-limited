"""Single source of timestamps. All stored timestamps are UTC ISO-8601 strings."""

from datetime import UTC, datetime


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def utc_compact() -> str:
    """Timestamp safe for file names, e.g. 20261215T113000Z."""
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
