"""Safe zip extraction that prevents zip-slip attacks."""

import zipfile
from pathlib import Path


class UnsafeArchiveError(ValueError):
    """Raised when a zip entry attempts to escape the target directory."""


def safe_extract_zip(zip_path: Path, extract_dir: Path) -> Path:
    """Extract a zip file safely, preventing zip-slip attacks.

    Returns the extract_dir.
    """
    extract_dir = extract_dir.resolve()
    extract_dir.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(zip_path, "r") as zf:
        for entry in zf.infolist():
            # Resolve the full destination path
            dest = (extract_dir / entry.filename).resolve()

            # Block paths that escape outside extract_dir
            if not str(dest).startswith(str(extract_dir) + "/") and dest != extract_dir:
                raise UnsafeArchiveError(
                    f"Zip-slip detected: {entry.filename!r} resolves to {dest!r}, "
                    f"which is outside {extract_dir!r}"
                )

            # Block absolute paths and .. components (extra safety)
            if entry.filename.startswith("/") or ".." in entry.filename.split("/"):
                raise UnsafeArchiveError(
                    f"Dangerous zip entry: {entry.filename!r}"
                )

            if entry.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(entry) as src, open(dest, "wb") as dst:
                    dst.write(src.read())

    return extract_dir
