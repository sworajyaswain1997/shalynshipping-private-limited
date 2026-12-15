"""Filesystem locations and logging configuration.

All application data stays on the local machine. Nothing here performs network access.
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from shipdocs import APP_NAME

ENV_HOME = "SHIPDOCS_HOME"


def default_data_root() -> Path:
    override = os.environ.get(ENV_HOME)
    if override:
        return Path(override).expanduser().resolve()
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / APP_NAME
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", home)) / APP_NAME
    return Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share")) / APP_NAME


def default_output_root(data_root: Path) -> Path:
    if os.environ.get(ENV_HOME):
        return data_root / "Generated"
    return Path.home() / "Documents" / APP_NAME / "Generated"


@dataclass(frozen=True)
class AppPaths:
    root: Path

    @property
    def database(self) -> Path:
        return self.root / "shipdocs.sqlite3"

    @property
    def backups(self) -> Path:
        return self.root / "backups"

    @property
    def template_store(self) -> Path:
        """Protected store of imported original templates (never modified in place)."""
        return self.root / "templates"

    @property
    def working(self) -> Path:
        """Scratch area for working copies (e.g. LibreOffice conversions)."""
        return self.root / "working"

    @property
    def logs(self) -> Path:
        return self.root / "logs"

    @property
    def default_output(self) -> Path:
        return default_output_root(self.root)

    def ensure(self) -> None:
        for d in (self.root, self.backups, self.template_store, self.working, self.logs):
            d.mkdir(parents=True, exist_ok=True)

    @classmethod
    def default(cls) -> AppPaths:
        return cls(default_data_root())


def configure_logging(paths: AppPaths, level: int = logging.INFO) -> None:
    root = logging.getLogger()
    if any(getattr(h, "_shipdocs", False) for h in root.handlers):
        return
    handler = logging.handlers.RotatingFileHandler(
        paths.logs / "shipdocs.log", maxBytes=5_000_000, backupCount=10, encoding="utf-8"
    )
    handler._shipdocs = True  # type: ignore[attr-defined]
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    root.addHandler(handler)
    root.setLevel(level)
