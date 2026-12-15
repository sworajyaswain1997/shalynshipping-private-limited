"""Clearly labelled page for modules that are not yet implemented."""

from __future__ import annotations

from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget

from shipdocs.ui.widgets import page_header, section_title


class PlaceholderPage(QWidget):
    def __init__(self, title: str, milestone: int, planned: list[str],
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.milestone = milestone
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(16)
        root.addWidget(page_header(title, f"Planned for Milestone {milestone}."))
        banner = QLabel(
            f"NOT YET OPERATIONAL — this module will be implemented in Milestone {milestone}. "
            "No actions are available here yet.")
        banner.setObjectName("NotOperationalBanner")
        banner.setWordWrap(True)
        root.addWidget(banner)
        panel = QFrame()
        panel.setObjectName("Panel")
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(18, 14, 18, 14)
        pl.addWidget(section_title("Planned functionality"))
        for item in planned:
            lbl = QLabel(f"•  {item}")
            lbl.setWordWrap(True)
            pl.addWidget(lbl)
        root.addWidget(panel)
        root.addStretch(1)
