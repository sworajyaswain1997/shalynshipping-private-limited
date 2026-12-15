"""Application configuration and manual backup."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from shipdocs.app import AppContext
from shipdocs.services.environment import find_libreoffice
from shipdocs.services.settings import SETTINGS, SettingsError
from shipdocs.ui.widgets import page_header, section_title


def _ro(text: str) -> QLineEdit:
    e = QLineEdit(text)
    e.setReadOnly(True)
    return e


class SettingsPage(QWidget):
    def __init__(self, ctx: AppContext, parent: QWidget | None = None):
        super().__init__(parent)
        self.ctx = ctx
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(16)
        root.addWidget(page_header("Settings", "Local configuration. All data stays on this Mac."))

        panel = QFrame()
        panel.setObjectName("Panel")
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(18, 14, 18, 14)
        pl.addWidget(section_title("Application settings"))
        form = QFormLayout()
        pl.addLayout(form)

        self.output_root = QLineEdit()
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_output)
        form.addRow(SETTINGS["output_root"].label, self._with_button(self.output_root, browse))

        self.libreoffice = QLineEdit()
        self.libreoffice.setPlaceholderText("Leave empty to auto-detect")
        detect = QPushButton("Detect")
        detect.clicked.connect(self._detect_libreoffice)
        form.addRow(SETTINGS["libreoffice_path"].label, self._with_button(self.libreoffice, detect))

        self.retention = QSpinBox()
        self.retention.setRange(1, 365)
        form.addRow(SETTINGS["backup_retention_count"].label, self.retention)

        self.auto_backup = QCheckBox()
        form.addRow(SETTINGS["auto_backup_on_startup"].label, self.auto_backup)

        self.operator = QLineEdit()
        self.operator.setPlaceholderText(f"Audit logs always record the macOS user: {ctx.audit.actor}")
        form.addRow(SETTINGS["operator_display_name"].label, self.operator)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.revert_button = QPushButton("Revert")
        self.revert_button.clicked.connect(self.load)
        self.save_button = QPushButton("Save settings")
        self.save_button.setObjectName("PrimaryButton")
        self.save_button.clicked.connect(self.save)
        buttons.addWidget(self.revert_button)
        buttons.addWidget(self.save_button)
        pl.addLayout(buttons)
        root.addWidget(panel)

        info = QFrame()
        info.setObjectName("Panel")
        il = QVBoxLayout(info)
        il.setContentsMargins(18, 14, 18, 14)
        il.addWidget(section_title("Storage and backups"))
        iform = QFormLayout()
        p = ctx.paths
        iform.addRow("Data folder", _ro(str(p.root)))
        iform.addRow("Database", _ro(str(p.database)))
        iform.addRow("Backups", _ro(str(p.backups)))
        iform.addRow("Protected template store", _ro(str(p.template_store)))
        iform.addRow("Logs", _ro(str(p.logs)))
        il.addLayout(iform)
        brow = QHBoxLayout()
        self.backup_status = QLabel()
        brow.addWidget(self.backup_status, 1)
        self.backup_button = QPushButton("Back up now")
        self.backup_button.clicked.connect(self.backup_now)
        brow.addWidget(self.backup_button)
        il.addLayout(brow)
        root.addWidget(info)
        root.addStretch(1)
        self.load()

    @staticmethod
    def _with_button(edit: QLineEdit, button: QPushButton) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(edit, 1)
        lay.addWidget(button)
        return w

    def load(self) -> None:
        s = self.ctx.settings
        self.output_root.setText(s.get("output_root"))
        self.libreoffice.setText(s.get("libreoffice_path"))
        self.retention.setValue(s.get("backup_retention_count"))
        self.auto_backup.setChecked(s.get("auto_backup_on_startup"))
        self.operator.setText(s.get("operator_display_name"))
        self._refresh_backup_status()

    def _refresh_backup_status(self) -> None:
        latest = self.ctx.backups.latest()
        self.backup_status.setText(f"Latest backup: {latest.path.name}" if latest else "No backups yet.")

    def values(self) -> dict:
        return {
            "output_root": self.output_root.text(),
            "libreoffice_path": self.libreoffice.text(),
            "backup_retention_count": self.retention.value(),
            "auto_backup_on_startup": self.auto_backup.isChecked(),
            "operator_display_name": self.operator.text(),
        }

    def save(self) -> bool:
        try:
            changed = self.ctx.settings.set_many(self.values())
        except SettingsError as exc:
            QMessageBox.warning(self, "Invalid setting", str(exc))
            return False
        QMessageBox.information(
            self, "Settings", f"Saved {len(changed)} change(s)." if changed else "No changes to save.")
        self.load()
        return True

    def backup_now(self) -> None:
        info = self.ctx.backups.create("manual")
        self.ctx.backups.prune(self.ctx.settings.get("backup_retention_count"))
        self._refresh_backup_status()
        QMessageBox.information(self, "Backup", f"Backup created and verified:\n{info.path}")

    def _browse_output(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Generated documents folder", self.output_root.text())
        if d:
            self.output_root.setText(d)

    def _detect_libreoffice(self) -> None:
        found = find_libreoffice(None)
        if found:
            self.libreoffice.setText(str(found))
        else:
            QMessageBox.information(
                self, "LibreOffice",
                "LibreOffice was not found. Install it from libreoffice.org into /Applications, "
                "or enter the path to the soffice executable.")
