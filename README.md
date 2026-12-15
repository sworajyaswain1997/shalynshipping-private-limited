# ShipDocs — Ship Documentation Automation System

Internal, offline-first macOS desktop application for Shalyn Shipping that prepares the
~60 official vessel, port and customs documents required for each vessel arrival.
Accuracy, traceability and human approval take priority over speed.

**Status: Milestone 2 of 8.** Working: dashboard, settings and Vessel Management (vessels,
voyages, cargo, agencies, contacts, with history). Templates, generation, verification,
processing history and the audit log viewer are not yet operational.
See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design, milestone plan and
Python 3.14 compatibility notes.

## Requirements

- macOS Tahoe (Intel x86_64 supported), Python **3.14** (standard build — not the free-threaded `3.14t`)
- LibreOffice (optional until Milestone 5; needed for legacy DOC/XLS) — install into `/Applications`

## Setup

If a virtual environment already exists, reuse it; otherwise:

```bash
python3.14 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
# exact, verified versions for macOS x86_64 + Python 3.14:
# pip install -r requirements-lock-macos-x86_64.txt
```

## Run

```bash
python -m shipdocs
```

Data is stored locally in `~/Library/Application Support/ShipDocs` (database, backups,
protected template store, logs). Set `SHIPDOCS_HOME=/some/folder` to use a different
location (e.g. for training/testing). Generated documents default to
`~/Documents/ShipDocs/Generated` and can be changed in Settings.

## Tests

```bash
python -m pytest
```

Tests use only fictitious dummy vessel data and run the UI headlessly
(`QT_QPA_PLATFORM=offscreen`).
