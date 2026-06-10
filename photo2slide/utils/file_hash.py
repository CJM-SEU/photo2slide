"""File hashing utilities."""

import hashlib
from pathlib import Path


def sha256_hex(file_path: Path) -> str:
    """Return the SHA-256 hex digest of a file's contents."""
    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def file_size(file_path: Path) -> int:
    """Return the file size in bytes."""
    return file_path.stat().st_size
