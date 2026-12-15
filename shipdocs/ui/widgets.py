"""Reusable UI building blocks."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from shipdocs.ui.theme import STATUS_COLOURS


class StatCard(QFrame):
    def __init__(self, label: str, hint: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        self.value_label = QLabel("–")
        self.value_label.setObjectName("CardValue")
        self.label = QLabel(label)
        self.label.setObjectName("CardLabel")
        self.hint = QLabel(hint)
        self.hint.setObjectName("CardHint")
        self.hint.setWordWrap(True)
        for w in (self.value_label, self.label, self.hint):
            lay.addWidget(w)

    def set_value(self, value: object, hint: str | None = None) -> None:
        self.value_label.setText(str(value))
        if hint is not None:
            self.hint.setText(hint)


class StatusPill(QLabel):
    def __init__(self, text: str = "", status: str = "NEUTRAL", parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_status(status, text)

    def set_status(self, status: str, text: str | None = None) -> None:
        fg, bg = STATUS_COLOURS.get(status, STATUS_COLOURS["NEUTRAL"])
        self.status = status
        if text is not None:
            self.setText(text)
        self.setStyleSheet(
            f"background:{bg}; color:{fg}; border-radius:10px; padding:3px 10px; font-weight:600;")


def page_header(title: str, subtitle: str) -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    t = QLabel(title)
    t.setObjectName("PageTitle")
    s = QLabel(subtitle)
    s.setObjectName("PageSubtitle")
    s.setWordWrap(True)
    lay.addWidget(t)
    lay.addWidget(s)
    return w


def section_title(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("SectionTitle")
    return lbl


def status_row(label: str, pill: StatusPill, detail: QLabel) -> QWidget:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 4, 0, 4)
    name = QLabel(label)
    name.setMinimumWidth(150)
    lay.addWidget(name)
    pill.setMinimumWidth(110)
    lay.addWidget(pill)
    detail.setWordWrap(True)
    detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    lay.addWidget(detail, 1)
    return w


def read_only_table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.verticalHeader().setVisible(False)
    t.setAlternatingRowColors(False)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    return t


def fill_table(table: QTableWidget, rows: list[list[object]]) -> None:
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            table.setItem(r, c, QTableWidgetItem("" if value is None else str(value)))
