"""Main window: sidebar navigation and page stack."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMainWindow, QStackedWidget,
    QVBoxLayout, QWidget,
)

from shipdocs import APP_DISPLAY_NAME, APP_NAME, __version__
from shipdocs.app import AppContext
from shipdocs.ui.pages.dashboard import DashboardPage
from shipdocs.ui.pages.placeholder import PlaceholderPage
from shipdocs.ui.pages.settings import SettingsPage

PLANNED: dict[str, tuple[int, list[str]]] = {
    "Vessel Management": (2, [
        "Vessel profiles (identification and particulars) with validation of IMO/MMSI check digits",
        "Voyage (port call) records separated from permanent vessel data",
        "Cargo, personnel and agency details",
        "Full revision history of every vessel profile",
    ]),
    "Document Templates": (3, [
        "Import DOC, DOCX, XLS, XLSX and PDF templates into a protected store (originals never modified)",
        "Categories, enable/disable, versioning and preview",
        "Per-template field mappings with required, protected and expected-occurrence rules",
        "Detection of unsupported document structures",
    ]),
    "Document Generation": (4, [
        "Select vessel, voyage and templates; validate inputs; confirm before generating",
        "Deterministic, mapping-driven replacement in DOCX/XLSX (incl. split runs, tables, headers, footers)",
        "Legacy DOC/XLS handled on LibreOffice-converted working copies",
        "Output to Generated/<Vessel>/<Rotation>/ without ever overwriting earlier output",
    ]),
    "Verification Centre": (5, [
        "Independent verification of vessel, voyage and cargo values",
        "Detection of leftover old values and missing mapped fields",
        "Structure and formatting comparison against the source template",
        "GREEN / YELLOW / RED status; incomplete verification is never GREEN",
    ]),
    "Processing History": (6, [
        "History of generation runs with frozen input data",
        "Review screen: original vs generated, differences, errors and warnings",
        "Approve / reject / return for correction with approval history",
    ]),
    "Audit Logs": (6, [
        "Searchable, filterable view of the append-only, hash-chained audit log",
        "Export of audit records",
    ]),
}

NAV_ORDER = [
    "Dashboard", "Vessel Management", "Document Templates", "Document Generation",
    "Verification Centre", "Processing History", "Audit Logs", "Settings",
]


class MainWindow(QMainWindow):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle(APP_DISPLAY_NAME)
        self.resize(1360, 860)
        self.setMinimumSize(1100, 700)

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(256)
        sl = QVBoxLayout(sidebar)
        sl.setContentsMargins(0, 0, 0, 0)
        title = QLabel(APP_NAME)
        title.setObjectName("SidebarTitle")
        subtitle = QLabel("Ship Documentation Automation")
        subtitle.setObjectName("SidebarSubtitle")
        sl.addWidget(title)
        sl.addWidget(subtitle)
        self.nav = QListWidget()
        self.nav.setObjectName("NavList")
        self.nav.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sl.addWidget(self.nav, 1)
        footer = QLabel(f"v{__version__} · Offline · {ctx.audit.actor}")
        footer.setObjectName("SidebarFooter")
        sl.addWidget(footer)
        layout.addWidget(sidebar)

        self.stack = QStackedWidget()
        self.stack.setObjectName("ContentArea")
        layout.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self.pages: dict[str, QWidget] = {}
        for name in NAV_ORDER:
            if name == "Dashboard":
                page = DashboardPage(ctx)
            elif name == "Settings":
                page = SettingsPage(ctx)
            else:
                milestone, planned = PLANNED[name]
                page = PlaceholderPage(name, milestone, planned)
            self.pages[name] = page
            self.stack.addWidget(page)
            label = name if name in ("Dashboard", "Settings") else f"{name}   ·  M{PLANNED[name][0]}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.nav.addItem(item)

        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)

    def navigate(self, name: str) -> None:
        self.nav.setCurrentRow(NAV_ORDER.index(name))
