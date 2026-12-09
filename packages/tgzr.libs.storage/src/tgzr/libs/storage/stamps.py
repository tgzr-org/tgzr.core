"""What a push records with each file in the storage (its *stamp*), and the sidecars that hold
it for storages without object metadata (NAS, FTP).

A stamp is the file's content hash, who pushed it (an opaque member id: the org gives names)
and when. A backend writes it at upload and reads it back on demand (Details, or comparing a
file tgzr never copied). A sidecar is ``<folder>/.tgzr/storage_md/<name>.json``; it also holds
the stored file's size and time right after the push, so a file changed afterwards by anything
but tgzr makes its stamp stale (no stamp) instead of wrong.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

__all__ = ["RESERVED", "SIDECAR_FOLDER", "Stamp", "file_sha256", "same_second", "sidecar_path"]

RESERVED = ".tgzr"  # a name tgzr keeps in every folder of a storage: never listed, never copied
SIDECAR_FOLDER = f"{RESERVED}/storage_md"
CHUNK = 1024 * 1024


@dataclass(frozen=True)
class Stamp:
    """A pushed file's content hash (the backend's form, :meth:`StorageBackend.content_hash`),
    its pusher's member id (None: unknown) and the time of the push."""

    hash: str
    pushed_by: str | None
    pushed_at: datetime

    def to_json(self, size: int, modified: datetime | None) -> bytes:
        data: dict[str, Any] = {
            "hash": self.hash,
            "pushed_by": self.pushed_by,
            "pushed_at": self.pushed_at.isoformat(),
            "size": size,
            "modified": int(modified.timestamp()) if modified else None,
        }
        return json.dumps(data, indent=1).encode()

    @classmethod
    def from_json(cls, raw: bytes, size: int, modified: datetime | None) -> Stamp | None:
        """The stamp in a sidecar, or None when it is unreadable or no longer describes the
        file (its size or time changed since the push)."""
        try:
            data = json.loads(raw)
            stamp = cls(str(data["hash"]), data.get("pushed_by"), datetime.fromisoformat(data["pushed_at"]))
        except (ValueError, KeyError, TypeError):
            return None
        if data.get("size") != size or not same_second(data.get("modified"), modified):
            return None
        return stamp


def same_second(recorded: int | None, modified: datetime | None) -> bool:
    """A recorded time (whole seconds) and a listed one are the same: listings give seconds."""
    if modified is None or recorded is None:
        return recorded is None and modified is None
    return recorded == int(modified.timestamp())


def sidecar_path(path: str) -> str:
    """The storage path of the sidecar of the file at ``path``."""
    folder, _, name = path.rpartition("/")
    return f"{folder}/{SIDECAR_FOLDER}/{name}.json" if folder else f"{SIDECAR_FOLDER}/{name}.json"


def file_sha256(path: Path) -> str:
    """The SHA-256 of a file, in hex."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def now() -> datetime:
    return datetime.now(timezone.utc)
