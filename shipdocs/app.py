"""Application bootstrap: paths, logging, database, services and the Qt main window."""

from __future__ import annotations

import logging
import sys
import traceback
from dataclasses import dataclass, field

from shipdocs import APP_DISPLAY_NAME, APP_NAME, __version__
from shipdocs.config import AppPaths, configure_logging
from shipdocs.db import Database
from shipdocs.services.audit import AuditAction, AuditLogger
from shipdocs.services.backup import BackupService
from shipdocs.services.dashboard import DashboardService
from shipdocs.services.records import (
    AgencyService, CargoService, ContactService, VesselService, VoyageService,
)
from shipdocs.services.templates import MappingService, TemplateService
from shipdocs.services.settings import SettingsService

log = logging.getLogger(__name__)


@dataclass
class AppContext:
    paths: AppPaths
    db: Database
    audit: AuditLogger
    settings: SettingsService
    backups: BackupService
    dashboard: DashboardService
    vessels: VesselService
    voyages: VoyageService
    cargo: CargoService
    agencies: AgencyService
    contacts: ContactService
    templates: TemplateService
    mappings: MappingService
    startup_warnings: list[str] = field(default_factory=list)

    def close(self) -> None:
        self.db.close()


def build_context(paths: AppPaths | None = None, actor: str | None = None) -> AppContext:
    paths = paths or AppPaths.default()
    paths.ensure()
    configure_logging(paths)
    log.info("Starting %s %s (data: %s)", APP_NAME, __version__, paths.root)

    existed = paths.database.exists()
    db = Database(paths.database)
    audit = AuditLogger(db, actor)
    backups = BackupService(db, paths.backups, audit)

    def backup_before_migration(pending):
        if existed:
            backups.create("pre-migration", record_audit=False)

    applied = db.migrate(before_apply=backup_before_migration)
    if applied:
        with db.transaction() as conn:
            audit.record(conn, AuditAction.DATABASE_MIGRATED, entity_type="database",
                         details={"applied_versions": applied})

    settings = SettingsService(db, paths, audit)
    templates = TemplateService(db, audit, paths.template_store)
    ctx = AppContext(paths, db, audit, settings, backups, DashboardService(db),
                     vessels=VesselService(db, audit), voyages=VoyageService(db, audit),
                     cargo=CargoService(db, audit), agencies=AgencyService(db, audit),
                     contacts=ContactService(db, audit), templates=templates,
                     mappings=MappingService(db, audit, templates))

    integrity = db.integrity_check()
    if integrity != "ok":
        ctx.startup_warnings.append(f"Database integrity check failed: {integrity}")
    if db.foreign_key_violations():
        ctx.startup_warnings.append("Database contains foreign key violations.")
    chain = audit.verify_chain()
    if not chain.ok:
        ctx.startup_warnings.append(
            f"Audit log integrity check failed at entry {chain.first_broken_id}.")

    if existed and settings.get("auto_backup_on_startup"):
        try:
            backups.create("startup")
            backups.prune(settings.get("backup_retention_count"))
        except Exception as exc:
            log.exception("Startup backup failed")
            ctx.startup_warnings.append(f"Startup backup failed: {exc}")
    for w in ctx.startup_warnings:
        log.warning(w)
    return ctx


def _install_excepthook() -> None:
    from PySide6.QtWidgets import QApplication, QMessageBox

    def hook(exc_type, exc, tb):
        log.critical("Unhandled error", exc_info=(exc_type, exc, tb))
        if QApplication.instance() is not None:
            box = QMessageBox(QMessageBox.Icon.Critical, APP_NAME,
                              "An unexpected error occurred. No changes from the failed "
                              "action were saved.")
            box.setInformativeText(str(exc))
            box.setDetailedText("".join(traceback.format_exception(exc_type, exc, tb)))
            box.exec()
    sys.excepthook = hook


def main(argv: list[str] | None = None) -> int:
    from PySide6.QtWidgets import QApplication, QMessageBox

    from shipdocs.ui.main_window import MainWindow
    from shipdocs.ui.theme import apply_theme

    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_DISPLAY_NAME)
    app.setApplicationVersion(__version__)
    apply_theme(app)
    _install_excepthook()

    try:
        ctx = build_context()
    except Exception as exc:
        log.exception("Startup failed")
        QMessageBox.critical(None, APP_NAME, f"ShipDocs could not start safely.\n\n{exc}")
        return 1

    window = MainWindow(ctx)
    window.show()
    if ctx.startup_warnings:
        QMessageBox.warning(window, APP_NAME, "\n\n".join(ctx.startup_warnings))
    code = app.exec()
    ctx.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
