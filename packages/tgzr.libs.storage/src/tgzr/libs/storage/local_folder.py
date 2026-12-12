"""The marker in a storage's local folder (V3-D71): ``<local folder>/.tgzr/local_folder.json``.

Written by :class:`tgzr.libs.storage.Storages` when the local folder is set, and when a storage
opens without one (folders set before markers existed), for every storage type. It says which
storage the folder belongs to (org, storage name and id, type), so a folder is never shared by
two storages, and holds a random ``token`` a backend looks for on its side
(:meth:`StorageBackend.local_folder_problem`): a local folder the storage itself sees would copy
files onto themselves. No secrets. Tools may read it to find a file's storage offline.
"""

from __future__ import annotations

import os
import secrets
import socket
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel

from .stamps import RESERVED

__all__ = ["MARKER", "LocalMarker", "find_marker_above", "new_marker", "read_marker", "remove_marker", "write_marker"]

MARKER = f"{RESERVED}/local_folder.json"


class LocalMarker(BaseModel):
    org: str
    storage: str
    storage_id: str
    type: str
    token: str
    computer: str = ""
    set_at: datetime | None = None

    def same_storage(self, other: LocalMarker) -> bool:
        return (self.org, self.storage_id) == (other.org, other.storage_id)

    def describe(self) -> str:
        return f"storage {self.storage!r} of {self.org}"


def new_marker(org: str, storage: str, storage_id: str, type_name: str) -> LocalMarker:
    """A marker with a new token, for this computer, now."""
    return LocalMarker(
        org=org,
        storage=storage,
        storage_id=storage_id,
        type=type_name,
        token=secrets.token_hex(16),
        computer=socket.gethostname(),
        set_at=datetime.now(timezone.utc),
    )


def marker_path(folder: Path) -> Path:
    return folder.joinpath(*MARKER.split("/"))


def read_marker(folder: Path) -> LocalMarker | None:
    """The marker of ``folder``; None when it has none or it cannot be read (written again)."""
    try:
        return LocalMarker.model_validate_json(marker_path(folder).read_bytes())
    except (OSError, ValueError):
        return None


def write_marker(folder: Path, marker: LocalMarker) -> None:
    """Write ``marker`` in ``folder`` (created with its parents when missing)."""
    path = marker_path(folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"local_folder.{secrets.token_hex(4)}.tmp")  # another process may write too
    tmp.write_text(marker.model_dump_json(indent=1), encoding="utf-8")
    os.replace(tmp, path)


def remove_marker(folder: Path) -> None:
    """Remove the marker of ``folder``, and ``.tgzr`` when nothing else is in it."""
    path = marker_path(folder)
    path.unlink(missing_ok=True)
    try:
        path.parent.rmdir()
    except OSError:
        pass  # missing, or it holds something else


def find_marker_above(folder: Path) -> tuple[Path, LocalMarker] | None:
    """The nearest marker in a folder above ``folder`` (not ``folder`` itself)."""
    for parent in folder.parents:
        found = read_marker(parent)
        if found is not None:
            return parent, found
    return None
