"""Catalogue of data fields a template mapping may target, and value formatting.

Formatting only re-arranges the stored value (e.g. a date's order or letter case). Numbers
are never re-rounded or re-formatted, and units are never converted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from shipdocs.domain.fields import (
    AGENCY_FIELDS, CARGO_FIELDS, VESSEL_FIELDS, VOYAGE_FIELDS, FieldSpec, Kind, parse_when,
)

MAX_CARGO_LINES = 50
AS_ENTERED = "AS_ENTERED"

TEXT_FORMATS = {AS_ENTERED: "As entered", "UPPER": "UPPER CASE"}
DATE_FORMATS = {
    AS_ENTERED: "As entered (YYYY-MM-DD)",
    "DD/MM/YYYY": "%d/%m/%Y", "DD.MM.YYYY": "%d.%m.%Y", "DD-MM-YYYY": "%d-%m-%Y",
    "DD-MMM-YYYY": "%d-%b-%Y", "DD MMMM YYYY": "%d %B %Y", "MM/DD/YYYY": "%m/%d/%Y",
}
DATETIME_FORMATS = {
    AS_ENTERED: "As entered (YYYY-MM-DD HH:MM)",
    "DD/MM/YYYY HH:MM": "%d/%m/%Y %H:%M", "DD.MM.YYYY HH:MM": "%d.%m.%Y %H:%M",
    "DD-MMM-YYYY HH:MM": "%d-%b-%Y %H:%M", "DD/MM/YYYY HHMM hrs": "%d/%m/%Y %H%M hrs",
    "DATE ONLY DD/MM/YYYY": "%d/%m/%Y", "DATE ONLY DD-MMM-YYYY": "%d-%b-%Y", "TIME ONLY HH:MM": "%H:%M",
}
_SKIP = {"notes", "vessel_id", "agency_id", "voyage_id"}
_ENTITIES = (("vessel", "Vessel", VESSEL_FIELDS), ("voyage", "Voyage", VOYAGE_FIELDS),
             ("agency", "Agency", AGENCY_FIELDS))
_CARGO_RE = re.compile(r"^cargo\[(\d+)\]\.(\w+)$")


class FormatError(ValueError):
    pass


@dataclass(frozen=True)
class TargetField:
    key: str
    label: str
    entity: str
    column: str
    kind: Kind
    cargo_line: int | None = None


def _specs(fields: tuple[FieldSpec, ...]) -> list[FieldSpec]:
    return [f for f in fields if f.name not in _SKIP]


def base_fields() -> list[TargetField]:
    """All fields, with cargo represented by line 1 (any line 1..MAX_CARGO_LINES is valid)."""
    out = [TargetField(f"{ent}.{f.name}", f"{lbl}: {f.label}", ent, f.name, f.kind)
           for ent, lbl, specs in _ENTITIES for f in _specs(specs)]
    out += [TargetField(f"cargo[1].{f.name}", f"Cargo line 1: {f.label}", "cargo", f.name, f.kind, 1)
            for f in _specs(CARGO_FIELDS)]
    return out


def lookup(key: str) -> TargetField | None:
    m = _CARGO_RE.match(key or "")
    if m:
        line, col = int(m.group(1)), m.group(2)
        if not 1 <= line <= MAX_CARGO_LINES:
            return None
        spec = next((f for f in _specs(CARGO_FIELDS) if f.name == col), None)
        return spec and TargetField(key, f"Cargo line {line}: {spec.label}", "cargo", col, spec.kind, line)
    ent, _, col = (key or "").partition(".")
    for e, lbl, specs in _ENTITIES:
        if e == ent:
            spec = next((f for f in _specs(specs) if f.name == col), None)
            return spec and TargetField(key, f"{lbl}: {spec.label}", ent, col, spec.kind)
    return None


def cargo_key(line: int, column: str) -> str:
    return f"cargo[{line}].{column}"


def formats_for(kind: Kind) -> dict[str, str]:
    if kind is Kind.DATE:
        return DATE_FORMATS
    if kind is Kind.DATETIME:
        return DATETIME_FORMATS
    if kind in (Kind.DECIMAL, Kind.IMO, Kind.MMSI):
        return {AS_ENTERED: "As entered"}
    return TEXT_FORMATS


def render(value: str | None, kind: Kind, pattern: str | None) -> str:
    """Format a stored value for insertion. Raises FormatError instead of guessing."""
    if value is None or value == "":
        raise FormatError("value is empty")
    pattern = pattern or AS_ENTERED
    options = formats_for(kind)
    if pattern not in options:
        raise FormatError(f"format '{pattern}' is not valid for this field")
    if pattern == AS_ENTERED:
        return value
    if pattern == "UPPER":
        return value.upper()
    if kind is Kind.DATETIME and len(value) == 10 and ("H" in pattern and not pattern.startswith("DATE ONLY")):
        raise FormatError(f"'{value}' has no time, but the format '{pattern}' requires one")
    when: datetime = parse_when(value)
    # Month names are inserted explicitly: strftime's %b/%B follow the OS locale.
    fmt = options[pattern].replace("%b", _MONTHS[when.month - 1][:3]).replace("%B", _MONTHS[when.month - 1])
    return when.strftime(fmt)


_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
           "October", "November", "December")
