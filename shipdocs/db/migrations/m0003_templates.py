"""Milestone 3: template registry and mapping approval.

Mapping approval is recorded per template version as an append-only decision bound to a
SHA-256 of the exact mapping set, so any later change to the mappings invalidates it.
"""

SQL = r"""
ALTER TABLE templates ADD COLUMN is_archived INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1));
CREATE INDEX ix_templates_category ON templates(category);

CREATE TABLE mapping_approvals (
    id                   INTEGER PRIMARY KEY,
    template_version_id  INTEGER NOT NULL REFERENCES template_versions(id) ON DELETE RESTRICT,
    decision             TEXT NOT NULL CHECK (decision IN ('APPROVED', 'REVOKED')),
    mapping_set_sha256   TEXT NOT NULL CHECK (length(mapping_set_sha256) = 64),
    mapping_count        INTEGER NOT NULL CHECK (mapping_count >= 0),
    decided_by           TEXT NOT NULL,
    decided_at           TEXT NOT NULL,
    notes                TEXT
);
CREATE INDEX ix_mapping_approvals_version ON mapping_approvals(template_version_id);

CREATE TRIGGER trg_mapping_approvals_no_update BEFORE UPDATE ON mapping_approvals
BEGIN SELECT RAISE(ABORT, 'mapping_approvals is append-only'); END;
CREATE TRIGGER trg_mapping_approvals_no_delete BEFORE DELETE ON mapping_approvals
BEGIN SELECT RAISE(ABORT, 'mapping_approvals is append-only'); END;
"""
