"""File-format identification by extension *and* content signature."""

from __future__ import annotations

import zipfile
from pathlib import Path

EXTENSIONS = {".doc": "DOC", ".docx": "DOCX", ".xls": "XLS", ".xlsx": "XLSX", ".pdf": "PDF"}
REJECTED = {
    ".docm": "Macro-enabled Word files (.docm) are not accepted. Save the template as .docx.",
    ".xlsm": "Macro-enabled Excel files (.xlsm) are not accepted. Save the template as .xlsx.",
    ".dotx": "Word template files (.dotx) are not accepted. Save the template as .docx.",
    ".xltx": "Excel template files (.xltx) are not accepted. Save the template as .xlsx.",
}
OLE_MAGIC = bytes.fromhex("D0CF11E0A1B11AE1")
MAX_BYTES = 200 * 1024 * 1024


class FormatProblem(Exception):
    pass


def identify(path: Path) -> str:
    """Return DOC/DOCX/XLS/XLSX/PDF, or raise FormatProblem explaining why the file is refused."""
    ext = path.suffix.lower()
    if ext in REJECTED:
        raise FormatProblem(REJECTED[ext])
    if ext not in EXTENSIONS:
        raise FormatProblem(f"Unsupported file type '{ext or '(none)'}'. Accepted: DOC, DOCX, XLS, XLSX, PDF.")
    if not path.is_file():
        raise FormatProblem("The file does not exist or is not a regular file.")
    size = path.stat().st_size
    if size == 0:
        raise FormatProblem("The file is empty.")
    if size > MAX_BYTES:
        raise FormatProblem(f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    fmt = EXTENSIONS[ext]
    with path.open("rb") as fh:
        head = fh.read(8)
    if fmt in ("DOCX", "XLSX"):
        if head.startswith(OLE_MAGIC):
            raise FormatProblem("The file is password-protected (encrypted) or is really a legacy "
                                f"{'.doc' if fmt == 'DOCX' else '.xls'} file. Remove the password or save it "
                                f"as a normal .{fmt.lower()} and import again.")
        if not head.startswith(b"PK"):
            raise FormatProblem(f"The file is not a valid .{fmt.lower()} file (wrong file signature).")
        required = "word/document.xml" if fmt == "DOCX" else "xl/workbook.xml"
        try:
            with zipfile.ZipFile(path) as zf:
                if required not in zf.namelist():
                    raise FormatProblem(f"The file is not a valid .{fmt.lower()} file ({required} is missing).")
                bad = zf.testzip()
                if bad:
                    raise FormatProblem(f"The file is damaged (corrupt part {bad}).")
        except zipfile.BadZipFile as exc:
            raise FormatProblem(f"The file is damaged or not a valid .{fmt.lower()} file ({exc}).") from exc
    elif fmt in ("DOC", "XLS"):
        if not head.startswith(OLE_MAGIC):
            hint = (" It appears to be a newer Office file renamed to an old extension."
                    if head.startswith(b"PK") else "")
            raise FormatProblem(f"The file is not a valid .{fmt.lower()} file (wrong file signature).{hint}")
    elif not head.startswith(b"%PDF-"):
        raise FormatProblem("The file is not a valid PDF (wrong file signature).")
    return fmt
