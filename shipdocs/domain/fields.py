"""Field definitions and value validation for vessel, voyage, cargo and agency records.

Values are validated but never rewritten: text is only trimmed of surrounding whitespace
and numbers/dates are stored exactly as typed once they pass validation. Empty input is
stored as NULL; nothing is ever filled in automatically.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any


class Kind(StrEnum):
    TEXT = "text"
    MULTILINE = "multiline"
    IMO = "imo"
    MMSI = "mmsi"
    DECIMAL = "decimal"
    DATE = "date"
    DATETIME = "datetime"
    EMAIL = "email"
    CHOICE = "choice"
    REF = "ref"


@dataclass(frozen=True)
class FieldSpec:
    name: str
    label: str
    kind: Kind = Kind.TEXT
    required: bool = False
    group: str = ""
    choices: tuple[str, ...] = ()
    hint: str = ""


_DECIMAL_RE = re.compile(r"^\d+(\.\d+)?$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}( \d{2}:\d{2})?$")
_DATE_FMT = "%Y-%m-%d"
_DATETIME_FMT = "%Y-%m-%d %H:%M"
GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
CIN_RE = re.compile(r"^[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}$")


def imo_checksum_ok(imo: str) -> bool:
    """IMO ship identification number check digit (SOLAS XI-1/3): the first six digits
    weighted 7..2, summed; the last digit of the sum equals the seventh digit."""
    if len(imo) != 7 or not imo.isdigit():
        return False
    total = sum(int(d) * w for d, w in zip(imo[:6], range(7, 1, -1)))
    return total % 10 == int(imo[6])


def parse_when(value: str) -> datetime:
    """Parse a validated DATE or DATETIME value."""
    fmt = _DATETIME_FMT if len(value) > 10 else _DATE_FMT
    return datetime.strptime(value, fmt)


def normalize(spec: FieldSpec, raw: Any) -> tuple[Any, str | None]:
    """Return (stored value, error message)."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None, (f"{spec.label} is required." if spec.required else None)
    if spec.kind is Kind.REF:
        try:
            return int(raw), None
        except (TypeError, ValueError):
            return None, f"{spec.label} is invalid."
    text = str(raw).strip()
    match spec.kind:
        case Kind.IMO:
            if len(text) != 7 or not text.isdigit():
                return None, f"{spec.label} must be exactly 7 digits (without the 'IMO' prefix)."
            if not imo_checksum_ok(text):
                return None, f"{spec.label} {text} fails the IMO check-digit validation."
        case Kind.MMSI:
            if len(text) != 9 or not text.isdigit():
                return None, f"{spec.label} must be exactly 9 digits."
        case Kind.DECIMAL:
            if not _DECIMAL_RE.match(text):
                return None, (f"{spec.label} must be a plain number such as 32456.70 "
                              "(no commas, spaces or units).")
        case Kind.DATE:
            try:
                if not _DATE_RE.match(text):
                    raise ValueError
                datetime.strptime(text, _DATE_FMT)
            except ValueError:
                return None, f"{spec.label} must be a valid date in the form YYYY-MM-DD."
        case Kind.DATETIME:
            try:
                if not _DATETIME_RE.match(text):
                    raise ValueError
                parse_when(text)
            except ValueError:
                return None, f"{spec.label} must be YYYY-MM-DD or YYYY-MM-DD HH:MM (24-hour)."
        case Kind.EMAIL:
            if not _EMAIL_RE.match(text):
                return None, f"{spec.label} is not a valid e-mail address."
        case Kind.CHOICE:
            if text not in spec.choices:
                return None, f"{spec.label} must be one of: {', '.join(spec.choices)}."
    return text, None


IDENT, PART, OTHER = "Identification", "Particulars", "Other"

VESSEL_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("name", "Vessel name", required=True, group=IDENT),
    FieldSpec("previous_name", "Previous vessel name", group=IDENT),
    FieldSpec("imo_number", "IMO number", Kind.IMO, group=IDENT, hint="7 digits, e.g. 9074729"),
    FieldSpec("mmsi_number", "MMSI", Kind.MMSI, group=IDENT, hint="9 digits"),
    FieldSpec("call_sign", "Call sign", group=IDENT),
    FieldSpec("flag", "Flag", group=IDENT),
    FieldSpec("vessel_type", "Vessel type", group=IDENT),
    FieldSpec("shipping_line", "Shipping line", group=IDENT),
    FieldSpec("registered_owner", "Registered owner", group=IDENT),
    FieldSpec("technical_manager", "Technical manager", group=IDENT),
    FieldSpec("grt", "GRT", Kind.DECIMAL, group=PART),
    FieldSpec("nrt", "NRT", Kind.DECIMAL, group=PART),
    FieldSpec("dwt", "DWT", Kind.DECIMAL, group=PART),
    FieldSpec("loa", "LOA", Kind.DECIMAL, group=PART),
    FieldSpec("beam", "Beam", Kind.DECIMAL, group=PART),
    FieldSpec("max_draft", "Maximum draft", Kind.DECIMAL, group=PART),
    FieldSpec("summer_draft", "Summer draft", Kind.DECIMAL, group=PART),
    FieldSpec("notes", "Notes", Kind.MULTILINE, group=OTHER),
)

VOYAGE_STATUSES = ("DRAFT", "ACTIVE", "COMPLETED", "CANCELLED")
OPEN_VOYAGE_STATUSES = ("DRAFT", "ACTIVE")
_DT_HINT = "YYYY-MM-DD HH:MM (local port time)"

VOYAGE_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("vessel_id", "Vessel", Kind.REF, required=True, group="Voyage"),
    FieldSpec("rotation_number", "Rotation number", group="Voyage"),
    FieldSpec("rotation_date", "Rotation date", Kind.DATE, group="Voyage", hint="YYYY-MM-DD"),
    FieldSpec("port_call_reference", "Port call reference", group="Voyage"),
    FieldSpec("agency_id", "Agent", Kind.REF, group="Voyage"),
    FieldSpec("status", "Voyage status", Kind.CHOICE, required=True, group="Voyage",
              choices=VOYAGE_STATUSES),
    FieldSpec("previous_port", "Previous port", group="Ports"),
    FieldSpec("last_port_of_call", "Last port", group="Ports"),
    FieldSpec("arrival_port", "Arrival port", group="Ports"),
    FieldSpec("departure_port", "Departure port", group="Ports"),
    FieldSpec("next_port", "Next port", group="Ports"),
    FieldSpec("eta", "ETA", Kind.DATETIME, group="Schedule", hint=_DT_HINT),
    FieldSpec("etb", "ETB", Kind.DATETIME, group="Schedule", hint=_DT_HINT),
    FieldSpec("etd", "ETD", Kind.DATETIME, group="Schedule", hint=_DT_HINT),
    FieldSpec("arrival_date", "Arrival date", Kind.DATETIME, group="Schedule", hint=_DT_HINT),
    FieldSpec("departure_date", "Departure date", Kind.DATETIME, group="Schedule", hint=_DT_HINT),
    FieldSpec("master_name", "Master's name", group="Personnel"),
    FieldSpec("crew_information", "Crew information", Kind.MULTILINE, group="Personnel"),
    FieldSpec("remarks", "Remarks", Kind.MULTILINE, group="Personnel"),
)

CARGO_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("voyage_id", "Voyage", Kind.REF, required=True, group="Cargo"),
    FieldSpec("description", "Cargo description", required=True, group="Cargo"),
    FieldSpec("cargo_type", "Cargo type", group="Cargo"),
    FieldSpec("quantity", "Cargo quantity", Kind.DECIMAL, group="Cargo",
              hint="Exactly as declared, e.g. 32456.700"),
    FieldSpec("unit", "Unit of measurement", group="Cargo", hint="As declared, e.g. MT. Never converted."),
    FieldSpec("loading_port", "Loading port", group="Ports"),
    FieldSpec("discharging_port", "Discharging port", group="Ports"),
    FieldSpec("shipper", "Shipper", group="Parties"),
    FieldSpec("consignee", "Consignee", group="Parties"),
    FieldSpec("notify_party", "Notify party", group="Parties"),
    FieldSpec("account_party", "Account party", group="Parties"),
    FieldSpec("declaration_details", "Cargo declaration details", Kind.MULTILINE, group="Declaration"),
)

AGENCY_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("name", "Company name", required=True, group="Company"),
    FieldSpec("address", "Registered address", Kind.MULTILINE, group="Company"),
    FieldSpec("office_address", "Office address", Kind.MULTILINE, group="Company"),
    FieldSpec("telephone", "Telephone", group="Company"),
    FieldSpec("email", "Email", Kind.EMAIL, group="Company"),
    FieldSpec("gst_number", "GST number (GSTIN)", group="Registration"),
    FieldSpec("cin_number", "CIN", group="Registration"),
    FieldSpec("licence_details", "Licence information", Kind.MULTILINE, group="Registration"),
    FieldSpec("port_registration", "Port registration information", Kind.MULTILINE, group="Registration"),
)

CONTACT_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("agency_id", "Agency", Kind.REF, required=True, group="Contact person"),
    FieldSpec("name", "Name", required=True, group="Contact person"),
    FieldSpec("designation", "Designation", group="Contact person"),
    FieldSpec("telephone", "Telephone", group="Contact person"),
    FieldSpec("email", "Email", Kind.EMAIL, group="Contact person"),
)
