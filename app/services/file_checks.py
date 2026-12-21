"""Upload validation: extension, size and magic-byte signature (never trust the extension alone)."""
from pathlib import Path

EXTENSION_TYPES = {
    ".pdf": "pdf",
    ".jpg": "image", ".jpeg": "image", ".png": "image", ".tif": "image", ".tiff": "image",
    ".xlsx": "spreadsheet", ".xls": "spreadsheet", ".csv": "spreadsheet",
}
ALLOWED_EXTENSIONS = set(EXTENSION_TYPES)


def file_type_for(extension: str) -> str | None:
    return EXTENSION_TYPES.get(extension.lower())


def verify_signature(path: Path, extension: str) -> None:
    """Raise ValueError when the file content does not match its extension (corrupted / renamed file)."""
    ext = extension.lower()
    with open(path, "rb") as f:
        head = f.read(4096)
    if not head:
        raise ValueError("File is empty")
    if ext == ".pdf":
        if b"%PDF-" not in head[:1024]:
            raise ValueError("File is not a valid PDF (missing %PDF header)")
    elif ext in {".jpg", ".jpeg"}:
        if not head.startswith(b"\xff\xd8"):
            raise ValueError("File is not a valid JPEG image")
    elif ext == ".png":
        if not head.startswith(b"\x89PNG"):
            raise ValueError("File is not a valid PNG image")
    elif ext in {".tif", ".tiff"}:
        if head[:4] not in (b"II*\x00", b"MM\x00*"):
            raise ValueError("File is not a valid TIFF image")
    elif ext == ".xlsx":
        if not head.startswith(b"PK"):
            raise ValueError("File is not a valid XLSX workbook")
    elif ext == ".xls":
        if not (head.startswith(b"\xd0\xcf\x11\xe0") or head.startswith(b"PK")):
            raise ValueError("File is not a valid XLS workbook")
    elif ext == ".csv":
        if b"\x00" in head:
            raise ValueError("File does not look like a text CSV (binary content)")
