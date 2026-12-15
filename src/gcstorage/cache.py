"""On-disk cache of raw HTTP response bodies, one file per key with a SHA-256 sidecar."""

import hashlib
import os
from pathlib import Path

from gcstorage.errors import CacheCorruptError

CHECKSUM_SUFFIX = ".sha256"


def sha256_text(text: str) -> str:
    """Return the hex SHA-256 digest of ``text`` encoded as UTF-8."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class RawCache:
    """Raw response bodies stored under ``root`` with a checksum per file.

    Writes go to a temporary file that is then renamed, so an interrupted download never
    leaves a truncated body behind a valid checksum. Reads verify the checksum.
    """

    def __init__(self, root: Path) -> None:
        self.root = root

    def path(self, key: str) -> Path:
        """Return the body path for ``key`` (a relative POSIX path)."""
        return self.root / key

    def contains(self, key: str) -> bool:
        """Return whether both the body and its checksum exist."""
        body = self.path(key)
        return body.is_file() and _checksum_path(body).is_file()

    def read(self, key: str) -> str:
        """Return the cached body for ``key``.

        Raises
        ------
        FileNotFoundError
            If the key is not cached.
        CacheCorruptError
            If the body does not match its checksum.
        """
        body_path = self.path(key)
        text = body_path.read_text(encoding="utf-8")
        expected = _checksum_path(body_path).read_text(encoding="utf-8").split()[0]
        if sha256_text(text) != expected:
            raise CacheCorruptError(f"checksum mismatch for {body_path}; delete it and re-download")
        return text

    def write(self, key: str, text: str) -> Path:
        """Store ``text`` under ``key`` atomically and return its path."""
        body_path = self.path(key)
        body_path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(body_path, text)
        _atomic_write(_checksum_path(body_path), f"{sha256_text(text)}  {body_path.name}\n")
        return body_path


def _checksum_path(body_path: Path) -> Path:
    return body_path.with_name(body_path.name + CHECKSUM_SUFFIX)


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
