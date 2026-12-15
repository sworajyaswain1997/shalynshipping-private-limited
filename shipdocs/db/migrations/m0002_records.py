"""Milestone 2: vessel, voyage, cargo, agency and contact record management.

Adds the voyage/cargo/agency fields required by the specification, agency contact
persons, and an append-only revision history for voyages, cargo, agencies and contacts
(vessels already have vessel_revisions). Existing rows are preserved; new columns are NULL.
"""

SQL = r"""
ALTER TABLE voyages ADD COLUMN arrival_port TEXT;
ALTER TABLE voyages ADD COLUMN departure_port TEXT;
ALTER TABLE voyages ADD COLUMN port_call_reference TEXT;
ALTER TABLE voyages ADD COLUMN remarks TEXT;
CREATE INDEX ix_voyages_status ON voyages(status);

ALTER TABLE cargo ADD COLUMN cargo_type TEXT;
ALTER TABLE cargo ADD COLUMN notify_party TEXT;
ALTER TABLE cargo ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1));

ALTER TABLE agencies ADD COLUMN office_address TEXT;
ALTER TABLE agencies ADD COLUMN gst_number TEXT;
ALTER TABLE agencies ADD COLUMN cin_number TEXT;
ALTER TABLE agencies ADD COLUMN port_registration TEXT;

CREATE TABLE agency_contacts (
    id           INTEGER PRIMARY KEY,
    agency_id    INTEGER NOT NULL REFERENCES agencies(id) ON DELETE RESTRICT,
    name         TEXT NOT NULL CHECK (length(trim(name)) > 0),
    designation  TEXT,
    telephone    TEXT,
    email        TEXT,
    is_active    INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE INDEX ix_agency_contacts_agency ON agency_contacts(agency_id);

CREATE TABLE record_revisions (
    id             INTEGER PRIMARY KEY,
    entity_type    TEXT NOT NULL CHECK (entity_type IN ('voyage', 'cargo', 'agency', 'contact')),
    entity_id      INTEGER NOT NULL,
    revision       INTEGER NOT NULL CHECK (revision >= 1),
    snapshot_json  TEXT NOT NULL,
    changed_by     TEXT NOT NULL,
    changed_at     TEXT NOT NULL,
    UNIQUE (entity_type, entity_id, revision)
);

CREATE TRIGGER trg_record_revisions_no_update BEFORE UPDATE ON record_revisions
BEGIN SELECT RAISE(ABORT, 'record_revisions is append-only'); END;
CREATE TRIGGER trg_record_revisions_no_delete BEFORE DELETE ON record_revisions
BEGIN SELECT RAISE(ABORT, 'record_revisions is append-only'); END;
"""
