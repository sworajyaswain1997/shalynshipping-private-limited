"""Dashboard: live counts, system health, vessel search and recent activity."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from shipdocs.app import AppContext
from shipdocs.services.environment import find_libreoffice
from shipdocs.ui.widgets import (
    StatCard, StatusPill, fill_table, page_header, read_only_table, section_title, status_row,
)


class DashboardPage(QWidget):
    vessel_activated = Signal(int)

    def __init__(self, ctx: AppContext, parent: QWidget | None = None):
        super().__init__(parent)
        self.ctx = ctx
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(16)

        top = QHBoxLayout()
        top.addWidget(page_header("Dashboard", "Overview of vessels, templates, documents and system health."), 1)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh)
        top.addWidget(self.refresh_button)
        root.addLayout(top)

        cards = QGridLayout()
        cards.setSpacing(12)
        self.card_vessels = StatCard("Vessels", "Active vessel profiles")
        self.card_voyages = StatCard("Open voyages", "Draft or active port calls")
        self.card_templates = StatCard("Templates", "Enabled document templates")
        self.card_pending = StatCard("Awaiting approval", "Generated documents pending review")
        self.card_red = StatCard("Critical (RED)", "Cannot be approved")
        self.card_yellow = StatCard("Warnings (YELLOW)", "Need human review")
        for i, card in enumerate((self.card_vessels, self.card_voyages, self.card_templates,
                                  self.card_pending, self.card_red, self.card_yellow)):
            cards.addWidget(card, 0, i)
        root.addLayout(cards)

        middle = QHBoxLayout()
        middle.setSpacing(12)
        root.addLayout(middle, 1)

        # System status panel
        status = QFrame()
        status.setObjectName("Panel")
        sl = QVBoxLayout(status)
        sl.setContentsMargins(18, 14, 18, 14)
        sl.addWidget(section_title("System status"))
        self.pill_db, self.lbl_db = StatusPill(), QLabel()
        self.pill_audit, self.lbl_audit = StatusPill(), QLabel()
        self.pill_backup, self.lbl_backup = StatusPill(), QLabel()
        self.pill_lo, self.lbl_lo = StatusPill(), QLabel()
        self.pill_offline, self.lbl_offline = StatusPill(), QLabel()
        sl.addWidget(status_row("Database", self.pill_db, self.lbl_db))
        sl.addWidget(status_row("Audit log integrity", self.pill_audit, self.lbl_audit))
        sl.addWidget(status_row("Last backup", self.pill_backup, self.lbl_backup))
        sl.addWidget(status_row("LibreOffice", self.pill_lo, self.lbl_lo))
        sl.addWidget(status_row("Network", self.pill_offline, self.lbl_offline))
        sl.addStretch(1)
        middle.addWidget(status, 1)

        # Vessel search panel
        search = QFrame()
        search.setObjectName("Panel")
        vl = QVBoxLayout(search)
        vl.setContentsMargins(18, 14, 18, 14)
        vl.addWidget(section_title("Vessel search"))
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Search by vessel name, previous name, IMO or call sign")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.textChanged.connect(self._run_search)
        vl.addWidget(self.search_box)
        self.vessel_table = read_only_table(["Vessel", "IMO", "Call sign", "Flag", "Type"])
        self.vessel_table.doubleClicked.connect(self._open_vessel)
        self.vessel_table.setToolTip("Double-click a vessel to open it in Vessel Management")
        vl.addWidget(self.vessel_table, 1)
        self.search_hint = QLabel()
        self.search_hint.setObjectName("CardHint")
        vl.addWidget(self.search_hint)
        middle.addWidget(search, 1)

        # Recent activity
        activity = QFrame()
        activity.setObjectName("Panel")
        al = QVBoxLayout(activity)
        al.setContentsMargins(18, 14, 18, 14)
        al.addWidget(section_title("Recent activity (audit log)"))
        self.activity_table = read_only_table(["Time (UTC)", "User", "Action", "Entity"])
        al.addWidget(self.activity_table)
        root.addWidget(activity, 1)

        self.refresh()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self.refresh()

    def refresh(self) -> None:
        s = self.ctx.dashboard.stats()
        self.card_vessels.set_value(s.vessels)
        self.card_voyages.set_value(s.open_voyages)
        self.card_templates.set_value(
            s.templates_enabled, f"Enabled of {s.templates_total} imported templates")
        self.card_pending.set_value(s.documents_pending_approval)
        self.card_red.set_value(s.documents_red)
        self.card_yellow.set_value(s.documents_yellow)
        self._refresh_status()
        self._run_search(self.search_box.text())
        fill_table(self.activity_table, [
            [r["occurred_at"], r["actor"], r["action"],
             f"{r['entity_type'] or ''} {r['entity_id'] or ''}".strip()]
            for r in self.ctx.audit.recent(15)
        ])

    def _refresh_status(self) -> None:
        db = self.ctx.db
        integrity = db.integrity_check()
        if integrity == "ok":
            self.pill_db.set_status("GREEN", "OK")
        else:
            self.pill_db.set_status("RED", "ERROR")
        self.lbl_db.setText(f"Schema v{db.schema_version()} · {db.path}")

        chain = self.ctx.audit.verify_chain()
        if chain.ok:
            self.pill_audit.set_status("GREEN", "VERIFIED")
            self.lbl_audit.setText(f"{chain.entries} entries, hash chain intact")
        else:
            self.pill_audit.set_status("RED", "BROKEN")
            self.lbl_audit.setText(f"Tampering or corruption detected at entry {chain.first_broken_id}")

        latest = self.ctx.backups.latest()
        if latest:
            self.pill_backup.set_status("GREEN", "OK")
            self.lbl_backup.setText(latest.path.name)
        else:
            self.pill_backup.set_status("YELLOW", "NONE YET")
            self.lbl_backup.setText("No backup exists yet. Use Settings → Back up now.")

        configured = self.ctx.settings.get("libreoffice_path")
        lo = find_libreoffice(configured)
        if lo:
            self.pill_lo.set_status("GREEN", "DETECTED")
            self.lbl_lo.setText(str(lo))
        elif configured:
            self.pill_lo.set_status("RED", "INVALID PATH")
            self.lbl_lo.setText(f"Configured path is not an executable: {configured}")
        else:
            self.pill_lo.set_status("YELLOW", "NOT FOUND")
            self.lbl_lo.setText("Required later for legacy DOC/XLS files (Milestone 4).")

        self.pill_offline.set_status("GREEN", "OFFLINE")
        self.lbl_offline.setText("ShipDocs makes no network connections.")

    def _run_search(self, text: str) -> None:
        rows = self.ctx.dashboard.search_vessels(text)
        fill_table(self.vessel_table, [
            [r["name"], r["imo_number"], r["call_sign"], r["flag"], r["vessel_type"]] for r in rows
        ])
        for i, r in enumerate(rows):
            self.vessel_table.item(i, 0).setData(Qt.ItemDataRole.UserRole, r["id"])
        if rows:
            self.search_hint.setText(f"{len(rows)} vessel(s)")
        elif text.strip():
            self.search_hint.setText("No matching vessels.")
        else:
            self.search_hint.setText("No vessels yet. Add vessels in Vessel Management.")

    def _open_vessel(self, index) -> None:
        item = self.vessel_table.item(index.row(), 0)
        if item is not None:
            self.vessel_activated.emit(item.data(Qt.ItemDataRole.UserRole))
