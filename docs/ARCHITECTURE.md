# ShipDocs architecture

## Principles

1. **Never fabricate, never guess.** Missing data stays missing and is reported; documents that
   cannot be processed safely are flagged for manual review.
2. **Originals are immutable.** Templates are copied into a protected store and checksummed
   (`template_versions` rows cannot be updated or deleted). Output is never written over
   previous output.
3. **Deterministic, explicit mappings.** Every template version has its own mapping rows
   (`source_text → target_field`, scope, rule, expected occurrence count, protected regions).
   No global find & replace, no AI at generation time.
4. **Independent verification.** Verification re-reads generated files and checks them against
   the frozen input snapshot; it does not trust the generator. Incomplete verification is never GREEN.
5. **Human approval, enforced in the database.** A trigger rejects approval of RED or unverified
   documents even if the UI had a bug.
6. **Traceability.** Append-only, SHA-256 hash-chained audit log; append-only approvals and
   vessel revisions; each generation run stores the exact input data used.
7. **Offline.** No network calls. LibreOffice is invoked as a local subprocess only.

## Layers

```
shipdocs/
  app.py              bootstrap: paths → logging → DB → migrations → services → UI
  config.py           local data locations (Application Support), logging
  timeutil.py         UTC ISO-8601 timestamps (single source)
  db/
    connection.py     SQLite connection, explicit BEGIN IMMEDIATE transactions, migrations
    migrations/       ordered, checksummed, append-only schema migrations
  services/           business logic, no Qt imports (fully unit-testable)
    audit.py          hash-chained audit logger + chain verification
    settings.py       typed, validated, audited settings
    backup.py         SQLite online backup + integrity check + retention
    environment.py    LibreOffice detection
    dashboard.py      read-only dashboard queries
  ui/                 PySide6 widgets only; calls services
    theme.py, widgets.py, main_window.py, pages/
  (later)
  engine/             M3–M4: inspectors and replacers per format (docx/xlsx/xls/doc/pdf)
  verification/       M5: independent checks + structure/format comparison
tests/                pytest + pytest-qt, dummy data only
```

## Data model (SQLite, migration 0001)

| Table | Purpose |
|---|---|
| `vessels` | Permanent vessel identity and particulars (IMO/MMSI format checked; IMO unique) |
| `vessel_revisions` | Append-only JSON snapshot after each vessel change (profile history) |
| `voyages` | Per-port-call data: rotation, ports, ETA/ETB/ETD, master, crew, agency |
| `cargo` | Cargo lines per voyage |
| `agencies` | Agency details and licence |
| `templates` / `template_versions` | Template records; immutable checksummed file versions |
| `template_mappings` | Explicit per-version field mappings, protected regions, approval of mappings |
| `generation_runs` | One bulk run per voyage, with frozen input snapshot and output folder |
| `generated_documents` | One row per output file; generation, verification and approval status |
| `verification_results` | Individual check results (category, GREEN/YELLOW/RED, expected/actual, location) |
| `approvals` | Append-only approve / reject / return decisions |
| `audit_logs` | Append-only, hash-chained audit trail |
| `application_settings` | Key/value settings |

Measurements and quantities are stored as **TEXT decimal strings exactly as entered** (no REAL),
so figures such as `32456.70` can never be altered by floating-point rounding. Dates are ISO-8601 text.

Safety features: foreign keys enforced (`ON DELETE RESTRICT`), WAL + `synchronous=FULL`, all writes
in explicit transactions, automatic verified backup on startup and before any schema migration,
startup integrity / foreign-key / audit-chain checks surfaced to the user, refusal to start if
a migration was edited or the database is newer than the application.

## Milestones

| # | Scope | Status |
|---|---|---|
| 1 | Structure, configuration, SQLite, dashboard | **Done** |
| 2 | Vessel / voyage / cargo / agency management, configurable fields | Planned |
| 3 | Word inspection, template import & versioning, field mapping UI | Planned |
| 4 | DOCX/XLSX generation, legacy DOC/XLS via LibreOffice, PDF classification | Planned |
| 5 | Verification engine, formatting comparison, reports | Planned |
| 6 | Approval workflow, audit log viewer, backup/restore UI | Planned |
| 7 | Full test suite incl. 60-document bulk test, PyInstaller `.app` | Planned |

## Python 3.14 / platform compatibility

All dependencies were resolved for **CPython 3.14 on macOS x86_64** (see
`requirements-lock-macos-x86_64.txt`).

| Item | Finding | Decision |
|---|---|---|
| PySide6 | 3.14 support starts at 6.10. Current macOS wheels are `universal2`, min. macOS 14 — fine on Tahoe. | `PySide6-Essentials>=6.10,<6.13`. Essentials avoids ~1 GB of WebEngine/Addons. |
| PyMuPDF | **2.x has no macOS x86_64 wheels** and pulls in onnxruntime/numpy. 1.26+ ships abi3 wheels that work on 3.14. | Pin `PyMuPDF>=1.26,<2`. |
| PyInstaller | 3.14 support starts at 6.16. Builds are for the host architecture: an Intel build is x86_64-only. | `pyinstaller>=6.16`; build on the Intel Mac. |
| Free-threaded 3.14t | PySide6 and several C extensions do not support it. | Use the standard python.org / Homebrew 3.14 build. |
| sqlite3 (3.12+) | Default datetime adapters are deprecated. | Timestamps stored as explicit ISO-8601 strings; explicit `autocommit=True` + manual transactions. |
| python-docx / openpyxl / xlrd | Pure Python, work on 3.14. `xlrd` 2.x reads `.xls` only and cannot write it; python-docx cannot read `.doc`. | Legacy files are converted to DOCX/XLSX working copies with LibreOffice; originals untouched (M4). Whether outputs for legacy templates must be delivered back as DOC/XLS is an open decision. |
| LibreOffice | Not a pip package; its bundled Python is unrelated to 3.14. | Called headless via `soffice --convert-to`; no UNO bridge needed. |
| Intel Mac | macOS Tahoe is Apple's final release for Intel Macs; some libraries are dropping x86_64 macOS wheels (e.g. PyMuPDF 2.x). | Keep upper bounds; re-check before upgrading. |
| PyMuPDF licence | AGPL / commercial. | Acceptable for internal, non-distributed use; review if that changes. |
