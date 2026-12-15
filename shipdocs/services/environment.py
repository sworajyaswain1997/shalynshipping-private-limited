"""Detection of optional local tools. Never downloads or installs anything."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

MAC_LIBREOFFICE = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")


def _is_executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def find_libreoffice(configured: str | None = None) -> Path | None:
    """Return the soffice executable, preferring an explicitly configured path.

    A configured path that is invalid is NOT silently replaced by auto-detection;
    the caller must surface it as a problem.
    """
    if configured:
        p = Path(configured).expanduser()
        return p if _is_executable(p) else None
    if _is_executable(MAC_LIBREOFFICE):
        return MAC_LIBREOFFICE
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return Path(found)
    return None
