"""Generic record form, history viewer and list panel used by the record-management pages."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from shipdocs.domain.fields import FieldSpec, Kind
from shipdocs.services.records import ConfirmationRequired, RecordError, RecordService, ValidationFailed

NONE_CHOICE = "— none —"


class RecordDialog(QDialog):
    """Form generated from field specs.

    ``on_save(values, accept_warnings)`` performs the write. Validation errors keep the
    dialog open and highlight the fields; warnings need explicit confirmation.
    Date/time fields are plain text: no value is ever pre-filled.
    """

    def __init__(self, title: str, fields: tuple[FieldSpec, ...], values: dict[str, Any] | None = None, *,
                 ref_options: dict[str, list[tuple[int, str]]] | None = None, hidden: tuple[str, ...] = (),
                 read_only: bool = False, on_save: Callable[[dict, bool], Any] | None = None,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(620)
        self.resize(680, 720)
        self.fields = tuple(f for f in fields if f.name not in hidden)
        self.fixed = {k: (values or {}).get(k) for k in hidden}
        self.on_save = on_save
        self.result_value: Any = None
        self.widgets: dict[str, QWidget] = {}
        values = values or {}
        ref_options = ref_options or {}

        root = QVBoxLayout(self)
        if not read_only:
            note = QLabel("Fields marked * are required. Leave unknown information empty — "
                          "ShipDocs never fills in missing values.")
            note.setWordWrap(True)
            note.setObjectName("PageSubtitle")
            root.addWidget(note)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        bl = QVBoxLayout(body)
        groups: dict[str, QFormLayout] = {}
        for spec in self.fields:
            if spec.group not in groups:
                box = QGroupBox(spec.group or "Details")
                groups[spec.group] = QFormLayout(box)
                bl.addWidget(box)
            w = self._make_widget(spec, values.get(spec.name), ref_options.get(spec.name, []), read_only)
            self.widgets[spec.name] = w
            label = spec.label + (" *" if spec.required and not read_only else "")
            groups[spec.group].addRow(label, w)
        bl.addStretch(1)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        buttons = QDialogButtonBox()
        if read_only:
            buttons.addButton(QDialogButtonBox.StandardButton.Close)
            buttons.rejected.connect(self.reject)
        else:
            self.save_button = buttons.addButton("Save", QDialogButtonBox.ButtonRole.AcceptRole)
            self.save_button.setObjectName("PrimaryButton")
            buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
            buttons.accepted.connect(self.save)
            buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    @staticmethod
    def _make_widget(spec: FieldSpec, value: Any, options: list[tuple[int, str]], read_only: bool) -> QWidget:
        if spec.kind is Kind.MULTILINE:
            w = QPlainTextEdit("" if value is None else str(value))
            w.setFixedHeight(70)
            w.setReadOnly(read_only)
            return w
        if spec.kind in (Kind.CHOICE, Kind.REF):
            w = QComboBox()
            if spec.kind is Kind.CHOICE:
                for c in spec.choices:
                    w.addItem(c, c)
            else:
                if not spec.required:
                    w.addItem(NONE_CHOICE, None)
                elif value is None:
                    w.addItem("Select…", None)
                for oid, text in options:
                    w.addItem(text, oid)
                if value is not None and w.findData(value) == -1:
                    # never silently re-point an existing link to another record
                    w.addItem(f"Record #{value} (currently linked)", value)
            idx = w.findData(value)
            w.setCurrentIndex(max(idx, 0))
            w.setEnabled(not read_only)
            return w
        w = QLineEdit("" if value is None else str(value))
        w.setReadOnly(read_only)
        if spec.hint:
            w.setPlaceholderText(spec.hint)
        return w

    def values(self) -> dict[str, Any]:
        out: dict[str, Any] = dict(self.fixed)
        for name, w in self.widgets.items():
            if isinstance(w, QPlainTextEdit):
                out[name] = w.toPlainText()
            elif isinstance(w, QComboBox):
                out[name] = w.currentData()
            else:
                out[name] = w.text()
        return out

    def set_value(self, name: str, value: Any) -> None:
        w = self.widgets[name]
        if isinstance(w, QPlainTextEdit):
            w.setPlainText(value)
        elif isinstance(w, QComboBox):
            w.setCurrentIndex(w.findData(value))
        else:
            w.setText(value)

    def _mark(self, errors: dict[str, str]) -> None:
        for name, w in self.widgets.items():
            w.setProperty("invalid", name in errors)
            w.setToolTip(errors.get(name, ""))
            w.style().unpolish(w)
            w.style().polish(w)

    def save(self, accept_warnings: bool = False) -> None:
        try:
            self.result_value = self.on_save(self.values(), accept_warnings)
        except ValidationFailed as exc:
            self._mark(exc.errors)
            QMessageBox.warning(self, "Please correct the following",
                                "\n".join(f"• {m}" for m in exc.errors.values()))
            return
        except ConfirmationRequired as exc:
            self._mark({})
            answer = QMessageBox.question(
                self, "Please confirm",
                "\n".join(f"• {w}" for w in exc.warnings) + "\n\nSave anyway? The warnings will be recorded "
                "in the audit log.")
            if answer == QMessageBox.StandardButton.Yes:
                self.save(accept_warnings=True)
            return
        except RecordError as exc:
            QMessageBox.warning(self, "Cannot save", str(exc))
            return
        self.accept()


class HistoryDialog(QDialog):
    def __init__(self, title: str, history: list[dict[str, Any]], parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(820, 480)
        lay = QVBoxLayout(self)
        rows = []
        for h in reversed(history):
            for fld, ch in h["changes"].items():
                if fld == "(created)":
                    rows.append([h["revision"], h["changed_at"], h["changed_by"], "Record created", "", ""])
                elif fld == "(baseline)":
                    rows.append([h["revision"], h["changed_at"], h["changed_by"],
                                 "Values before the first tracked change", "", ""])
                else:
                    rows.append([h["revision"], h["changed_at"], h["changed_by"], fld, ch["old"], ch["new"]])
        self.table = make_table(["Revision", "When (UTC)", "By", "Field", "Old value", "New value"])
        set_rows(self.table, rows)
        lay.addWidget(self.table)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        box.rejected.connect(self.reject)
        lay.addWidget(box)


def make_table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    t.verticalHeader().setVisible(False)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    t.horizontalHeader().setStretchLastSection(True)
    t.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
    t.setSortingEnabled(True)
    return t


def set_rows(table: QTableWidget, rows: list[list[Any]], ids: list[int] | None = None) -> None:
    """Fill a table, keeping each row's record id on its first cell."""
    table.setSortingEnabled(False)
    table.clearContents()
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            item = QTableWidgetItem()
            item.setData(Qt.ItemDataRole.DisplayRole,
                         value if isinstance(value, int) else ("" if value is None else str(value)))
            if c == 0 and ids is not None:
                item.setData(Qt.ItemDataRole.UserRole, ids[r])
            table.setItem(r, c, item)
    table.setSortingEnabled(True)
    table.resizeColumnsToContents()


@dataclass
class PanelConfig:
    title: str
    noun: str
    columns: list[tuple[str, Callable[[Any], Any]]]
    deactivate_label: str = "Archive"
    reactivate_label: str = "Restore"
    states: tuple[tuple[str, str], ...] = (("active", "Active"), ("inactive", "Archived"), ("all", "All"))
    hidden: tuple[str, ...] = ()
    ref_options: Callable[[dict], dict[str, list[tuple[int, str]]]] = field(default=lambda values: {})
    describe: Callable[[Any], str] = field(default=lambda row: str(row["id"]))
    deactivate_warning: str = "It will be hidden from normal lists but nothing is deleted."


class EntityPanel(QWidget):
    """Search, filter, sortable list and Add / Edit / View / Archive / Restore / History actions."""

    selection_changed = Signal(object)

    def __init__(self, service: RecordService, config: PanelConfig, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        self.cfg = config
        self.parent_id: int | None = None
        self.requires_parent = bool(config.hidden)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        title = QLabel(config.title)
        title.setObjectName("SectionTitle")
        bar.addWidget(title)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.reload)
        bar.addWidget(self.search, 1)
        self.state = QComboBox()
        for key, label in config.states:
            self.state.addItem(label, key)
        self.state.currentIndexChanged.connect(self.reload)
        bar.addWidget(self.state)
        self.buttons: dict[str, QPushButton] = {}
        for key, label, handler in (("add", f"Add {config.noun}", self.add), ("edit", "Edit", self.edit),
                                    ("view", "View", self.view),
                                    ("deactivate", config.deactivate_label, self.deactivate),
                                    ("reactivate", config.reactivate_label, self.reactivate),
                                    ("history", "History", self.history)):
            b = QPushButton(label)
            if key == "add":
                b.setObjectName("PrimaryButton")
            b.clicked.connect(handler)
            self.buttons[key] = b
            bar.addWidget(b)
        lay.addLayout(bar)
        self.table = make_table([c[0] for c in config.columns])
        self.table.itemSelectionChanged.connect(self._on_selection)
        self.table.doubleClicked.connect(lambda _: self.view())
        lay.addWidget(self.table, 1)
        self.count_label = QLabel()
        self.count_label.setObjectName("CardHint")
        lay.addWidget(self.count_label)
        self.reload()

    # ----------------------------------------------------------------- data
    def set_parent_id(self, parent_id: int | None) -> None:
        self.parent_id = parent_id
        self.reload()

    def reload(self) -> None:
        selected = self.selected_id()
        if self.requires_parent and self.parent_id is None:
            rows = []
        else:
            rows = self.service.list(self.search.text(), self.state.currentData(), self.parent_id)
        self.rows = {r["id"]: r for r in rows}
        set_rows(self.table, [[fn(r) for _, fn in self.cfg.columns] for r in rows], [r["id"] for r in rows])
        self.count_label.setText(f"{len(rows)} {self.cfg.noun}(s)")
        if selected in self.rows:
            self.select_id(selected)
        self._on_selection()

    def selected_id(self) -> int | None:
        items = self.table.selectedItems() if hasattr(self, "table") else []
        if not items:
            return None
        return self.table.item(items[0].row(), 0).data(Qt.ItemDataRole.UserRole)

    def select_id(self, record_id: int) -> None:
        for r in range(self.table.rowCount()):
            if self.table.item(r, 0).data(Qt.ItemDataRole.UserRole) == record_id:
                self.table.selectRow(r)
                return

    def _on_selection(self) -> None:
        rid = self.selected_id()
        row = self.rows.get(rid) if rid is not None else None
        active = row is not None and self.service.is_active(row)
        self.buttons["add"].setEnabled(not self.requires_parent or self.parent_id is not None)
        self.buttons["edit"].setEnabled(active)
        self.buttons["view"].setEnabled(row is not None)
        self.buttons["history"].setEnabled(row is not None)
        self.buttons["deactivate"].setEnabled(active)
        self.buttons["reactivate"].setEnabled(row is not None and not active)
        self.selection_changed.emit(rid)

    # -------------------------------------------------------------- actions
    def _dialog(self, title: str, values: dict, read_only: bool = False,
                on_save: Callable | None = None) -> RecordDialog:
        return RecordDialog(title, self.service.fields, values, ref_options=self.cfg.ref_options(values),
                            hidden=self.cfg.hidden, read_only=read_only, on_save=on_save, parent=self)

    def add(self) -> RecordDialog:
        values = {h: self.parent_id for h in self.cfg.hidden}
        parent_column = getattr(self.service, "parent_column", None)
        if parent_column and self.parent_id is not None:
            values[parent_column] = self.parent_id
        dlg = self._dialog(f"Add {self.cfg.noun}", values,
                           on_save=lambda v, ok: self.service.create(v, accept_warnings=ok))
        if dlg.exec():
            self.reload()
            self.select_id(dlg.result_value)
        dlg.deleteLater()
        return dlg

    def edit(self) -> None:
        rid = self.selected_id()
        if rid is None:
            return
        row = self.service.get(rid)
        revision = self.service.current_revision(rid)
        values = {k: row[k] for k in self.service.field_names}
        dlg = self._dialog(f"Edit {self.cfg.noun}: {self.cfg.describe(row)}", values,
                           on_save=lambda v, ok: self.service.update(rid, v, accept_warnings=ok,
                                                                     expected_revision=revision))
        if dlg.exec():
            self.reload()
        dlg.deleteLater()

    def view(self) -> None:
        rid = self.selected_id()
        if rid is None:
            return
        row = self.service.get(rid)
        values = {k: row[k] for k in self.service.field_names}
        dlg = self._dialog(f"{self.cfg.noun.capitalize()}: {self.cfg.describe(row)}", values, read_only=True)
        dlg.exec()
        dlg.deleteLater()

    def _set_active(self, active: bool) -> None:
        rid = self.selected_id()
        if rid is None:
            return
        row = self.service.get(rid)
        label = self.cfg.reactivate_label if active else self.cfg.deactivate_label
        text = f"{label} {self.cfg.noun} '{self.cfg.describe(row)}'?"
        if not active:
            text += "\n\n" + self.cfg.deactivate_warning
        if QMessageBox.question(self, label, text) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.service.set_active(rid, active)
        except RecordError as exc:
            QMessageBox.warning(self, label, str(exc))
        self.reload()

    def deactivate(self) -> None:
        self._set_active(False)

    def reactivate(self) -> None:
        self._set_active(True)

    def history(self) -> None:
        rid = self.selected_id()
        if rid is None:
            return
        row = self.service.get(rid)
        dlg = HistoryDialog(f"History: {self.cfg.describe(row)}", self.service.history(rid), self)
        dlg.exec()
        dlg.deleteLater()
