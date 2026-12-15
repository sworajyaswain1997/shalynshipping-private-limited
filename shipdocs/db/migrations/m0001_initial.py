"""Initial schema.

Design notes:
* Measurements and quantities (tonnages, drafts, cargo quantity) are stored as TEXT
  decimal strings exactly as entered, never as REAL, so no floating point rounding
  can alter an official figure.
* Dates/times are ISO-8601 TEXT.
* Vessel (permanent) data is separate from voyage (per port call) data.
* Audit logs, approvals, vessel revisions and template versions are append-only,
  enforced by triggers.
"""

SQL = r"""
CREATE TABLE agencies (
    id               INTEGER PRIMARY KEY,
    name             TEXT NOT NULL CHECK (length(trim(name)) > 0),
    address          TEXT,
    email            TEXT,
    telephone        TEXT,
    licence_details  TEXT,
    is_active        INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

CREATE TABLE vessels (
    id                 INTEGER PRIMARY KEY,
    name               TEXT NOT NULL CHECK (length(trim(name)) > 0),
    previous_name      TEXT,
    imo_number         TEXT UNIQUE CHECK (
                           imo_number IS NULL
                           OR (length(imo_number) = 7 AND imo_number NOT GLOB '*[^0-9]*')),
    mmsi_number        TEXT CHECK (
                           mmsi_number IS NULL
                           OR (length(mmsi_number) = 9 AND mmsi_number NOT GLOB '*[^0-9]*')),
    call_sign          TEXT,
    flag               TEXT,
    vessel_type        TEXT,
    shipping_line      TEXT,
    registered_owner   TEXT,
    technical_manager  TEXT,
    grt                TEXT,
    nrt                TEXT,
    dwt                TEXT,
    loa                TEXT,
    beam               TEXT,
    max_draft          TEXT,
    summer_draft       TEXT,
    notes              TEXT,
    is_archived        INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1)),
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);
CREATE INDEX ix_vessels_name ON vessels(name);

-- Full snapshot of a vessel profile after every change (profile history).
CREATE TABLE vessel_revisions (
    id             INTEGER PRIMARY KEY,
    vessel_id      INTEGER NOT NULL REFERENCES vessels(id) ON DELETE RESTRICT,
    revision       INTEGER NOT NULL CHECK (revision >= 1),
    snapshot_json  TEXT NOT NULL,
    changed_by     TEXT NOT NULL,
    changed_at     TEXT NOT NULL,
    UNIQUE (vessel_id, revision)
);

CREATE TABLE voyages (
    id                 INTEGER PRIMARY KEY,
    vessel_id          INTEGER NOT NULL REFERENCES vessels(id) ON DELETE RESTRICT,
    agency_id          INTEGER REFERENCES agencies(id) ON DELETE RESTRICT,
    rotation_number    TEXT,
    rotation_date      TEXT,
    previous_port      TEXT,
    next_port          TEXT,
    last_port_of_call  TEXT,
    eta                TEXT,
    etb                TEXT,
    etd                TEXT,
    arrival_date       TEXT,
    departure_date     TEXT,
    master_name        TEXT,
    crew_information   TEXT,
    status             TEXT NOT NULL DEFAULT 'DRAFT'
                           CHECK (status IN ('DRAFT', 'ACTIVE', 'COMPLETED', 'CANCELLED')),
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    UNIQUE (vessel_id, rotation_number)
);
CREATE INDEX ix_voyages_vessel ON voyages(vessel_id);
CREATE INDEX ix_voyages_agency ON voyages(agency_id);

CREATE TABLE cargo (
    id                   INTEGER PRIMARY KEY,
    voyage_id            INTEGER NOT NULL REFERENCES voyages(id) ON DELETE RESTRICT,
    sequence             INTEGER NOT NULL DEFAULT 1 CHECK (sequence >= 1),
    description          TEXT,
    quantity             TEXT,
    unit                 TEXT,
    loading_port         TEXT,
    discharging_port     TEXT,
    shipper              TEXT,
    consignee            TEXT,
    account_party        TEXT,
    declaration_details  TEXT,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL,
    UNIQUE (voyage_id, sequence)
);
CREATE INDEX ix_cargo_voyage ON cargo(voyage_id);

CREATE TABLE templates (
    id                INTEGER PRIMARY KEY,
    name              TEXT NOT NULL CHECK (length(trim(name)) > 0),
    category          TEXT,
    document_type     TEXT,
    file_format       TEXT NOT NULL CHECK (file_format IN ('DOC', 'DOCX', 'XLS', 'XLSX', 'PDF')),
    is_enabled        INTEGER NOT NULL DEFAULT 1 CHECK (is_enabled IN (0, 1)),
    -- PROTECTED_OFFICIAL: signed/stamped/licence documents; never modified automatically.
    protection_level  TEXT NOT NULL DEFAULT 'STANDARD'
                          CHECK (protection_level IN ('STANDARD', 'PROTECTED_OFFICIAL')),
    description       TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE TABLE template_versions (
    id                 INTEGER PRIMARY KEY,
    template_id        INTEGER NOT NULL REFERENCES templates(id) ON DELETE RESTRICT,
    version            INTEGER NOT NULL CHECK (version >= 1),
    original_filename  TEXT NOT NULL,
    stored_path        TEXT NOT NULL UNIQUE,
    sha256             TEXT NOT NULL CHECK (length(sha256) = 64),
    file_size          INTEGER NOT NULL CHECK (file_size >= 0),
    imported_by        TEXT NOT NULL,
    imported_at        TEXT NOT NULL,
    notes              TEXT,
    UNIQUE (template_id, version)
);
CREATE INDEX ix_template_versions_template ON template_versions(template_id);

-- Explicit per-template-version field mappings. No global find & replace.
CREATE TABLE template_mappings (
    id                    INTEGER PRIMARY KEY,
    template_version_id   INTEGER NOT NULL REFERENCES template_versions(id) ON DELETE RESTRICT,
    document_type         TEXT,
    source_text           TEXT NOT NULL CHECK (length(source_text) > 0),
    target_field          TEXT,
    location_scope        TEXT NOT NULL DEFAULT 'ANY',
    replacement_rule      TEXT NOT NULL DEFAULT 'EXACT',
    rule_options_json     TEXT,
    format_pattern        TEXT,
    is_required           INTEGER NOT NULL DEFAULT 1 CHECK (is_required IN (0, 1)),
    validation_rule       TEXT,
    expected_occurrences  INTEGER CHECK (expected_occurrences IS NULL OR expected_occurrences >= 0),
    is_protected          INTEGER NOT NULL DEFAULT 0 CHECK (is_protected IN (0, 1)),
    is_approved           INTEGER NOT NULL DEFAULT 0 CHECK (is_approved IN (0, 1)),
    approved_by           TEXT,
    approved_at           TEXT,
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL,
    CHECK (is_protected = 1 OR target_field IS NOT NULL),
    CHECK (is_approved = 0 OR (approved_by IS NOT NULL AND approved_at IS NOT NULL))
);
CREATE INDEX ix_template_mappings_version ON template_mappings(template_version_id);

CREATE TABLE generation_runs (
    id                   INTEGER PRIMARY KEY,
    voyage_id            INTEGER NOT NULL REFERENCES voyages(id) ON DELETE RESTRICT,
    started_by           TEXT NOT NULL,
    started_at           TEXT NOT NULL,
    completed_at         TEXT,
    output_dir           TEXT NOT NULL UNIQUE,
    -- Frozen copy of the vessel/voyage/cargo data used, for traceability.
    input_snapshot_json  TEXT NOT NULL,
    status               TEXT NOT NULL DEFAULT 'PENDING'
                             CHECK (status IN ('PENDING', 'RUNNING', 'COMPLETED', 'FAILED', 'CANCELLED')),
    summary              TEXT
);
CREATE INDEX ix_generation_runs_voyage ON generation_runs(voyage_id);

CREATE TABLE generated_documents (
    id                   INTEGER PRIMARY KEY,
    generation_run_id    INTEGER NOT NULL REFERENCES generation_runs(id) ON DELETE RESTRICT,
    template_version_id  INTEGER NOT NULL REFERENCES template_versions(id) ON DELETE RESTRICT,
    output_path          TEXT UNIQUE,
    output_sha256        TEXT,
    status               TEXT NOT NULL
                             CHECK (status IN ('GENERATED', 'FAILED', 'MANUAL_REVIEW_REQUIRED')),
    verification_status  TEXT NOT NULL DEFAULT 'PENDING'
                             CHECK (verification_status IN ('PENDING', 'GREEN', 'YELLOW', 'RED')),
    approval_status      TEXT NOT NULL DEFAULT 'PENDING'
                             CHECK (approval_status IN ('PENDING', 'APPROVED', 'REJECTED', 'RETURNED')),
    error_message        TEXT,
    created_at           TEXT NOT NULL,
    UNIQUE (generation_run_id, template_version_id)
);
CREATE INDEX ix_generated_documents_run ON generated_documents(generation_run_id);

CREATE TABLE verification_results (
    id                     INTEGER PRIMARY KEY,
    generated_document_id  INTEGER NOT NULL REFERENCES generated_documents(id) ON DELETE RESTRICT,
    check_code             TEXT NOT NULL,
    category               TEXT NOT NULL
                               CHECK (category IN ('VESSEL', 'VOYAGE', 'CARGO', 'INTEGRITY', 'FORMATTING', 'SYSTEM')),
    severity               TEXT NOT NULL CHECK (severity IN ('GREEN', 'YELLOW', 'RED')),
    message                TEXT NOT NULL,
    expected_value         TEXT,
    actual_value           TEXT,
    location               TEXT,
    created_at             TEXT NOT NULL
);
CREATE INDEX ix_verification_results_doc ON verification_results(generated_document_id);

CREATE TABLE approvals (
    id                               INTEGER PRIMARY KEY,
    generated_document_id            INTEGER NOT NULL REFERENCES generated_documents(id) ON DELETE RESTRICT,
    decision                         TEXT NOT NULL CHECK (decision IN ('APPROVED', 'REJECTED', 'RETURNED')),
    decided_by                       TEXT NOT NULL CHECK (length(trim(decided_by)) > 0),
    decided_at                       TEXT NOT NULL,
    comment                          TEXT,
    verification_status_at_decision  TEXT NOT NULL
);
CREATE INDEX ix_approvals_doc ON approvals(generated_document_id);

CREATE TABLE audit_logs (
    id            INTEGER PRIMARY KEY,
    occurred_at   TEXT NOT NULL,
    actor         TEXT NOT NULL,
    action        TEXT NOT NULL,
    entity_type   TEXT,
    entity_id     TEXT,
    details_json  TEXT,
    prev_hash     TEXT,
    row_hash      TEXT NOT NULL UNIQUE
);
CREATE INDEX ix_audit_logs_entity ON audit_logs(entity_type, entity_id);

CREATE TABLE application_settings (
    key         TEXT PRIMARY KEY,
    value       TEXT,
    updated_at  TEXT NOT NULL,
    updated_by  TEXT NOT NULL
);

-- ---------------------------------------------------------------- append-only guards
CREATE TRIGGER trg_audit_logs_no_update BEFORE UPDATE ON audit_logs
BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END;
CREATE TRIGGER trg_audit_logs_no_delete BEFORE DELETE ON audit_logs
BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END;

CREATE TRIGGER trg_approvals_no_update BEFORE UPDATE ON approvals
BEGIN SELECT RAISE(ABORT, 'approvals is append-only'); END;
CREATE TRIGGER trg_approvals_no_delete BEFORE DELETE ON approvals
BEGIN SELECT RAISE(ABORT, 'approvals is append-only'); END;

CREATE TRIGGER trg_vessel_revisions_no_update BEFORE UPDATE ON vessel_revisions
BEGIN SELECT RAISE(ABORT, 'vessel_revisions is append-only'); END;
CREATE TRIGGER trg_vessel_revisions_no_delete BEFORE DELETE ON vessel_revisions
BEGIN SELECT RAISE(ABORT, 'vessel_revisions is append-only'); END;

CREATE TRIGGER trg_template_versions_no_update BEFORE UPDATE ON template_versions
BEGIN SELECT RAISE(ABORT, 'template_versions is immutable'); END;
CREATE TRIGGER trg_template_versions_no_delete BEFORE DELETE ON template_versions
BEGIN SELECT RAISE(ABORT, 'template_versions is immutable'); END;

-- A document may only be approved when verification finished GREEN or YELLOW.
CREATE TRIGGER trg_approvals_require_verification BEFORE INSERT ON approvals
WHEN NEW.decision = 'APPROVED'
 AND (SELECT verification_status FROM generated_documents WHERE id = NEW.generated_document_id)
     NOT IN ('GREEN', 'YELLOW')
BEGIN SELECT RAISE(ABORT, 'document cannot be approved: verification is PENDING or RED'); END;

CREATE TRIGGER trg_generated_documents_no_red_approval
BEFORE UPDATE OF approval_status ON generated_documents
WHEN NEW.approval_status = 'APPROVED' AND NEW.verification_status NOT IN ('GREEN', 'YELLOW')
BEGIN SELECT RAISE(ABORT, 'document cannot be approved: verification is PENDING or RED'); END;
"""
