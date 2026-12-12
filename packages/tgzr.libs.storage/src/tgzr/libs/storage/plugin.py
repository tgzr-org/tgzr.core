"""The storage backend contract (V3-D63): a storage type's operations on a client.

A backend is a :class:`StorageBackend` subclass named by an entry point in the group
:data:`BACKENDS_GROUP` (``tgzr.storage.backends``), for the type of the same name::

    [project.entry-points."tgzr.storage.backends"]
    ftp = "tgzr.edge.storage.ftp:FtpBackend"

    class FtpBackend(StorageBackend):
        type = FTP  # the StorageType of the type's org module contract

        def __init__(self, config, credentials, client): ...
        def stat(self, path): ...

It implements primitives on **storage paths** (POSIX, relative to the storage's root, ``""``
the root itself): :class:`tgzr.libs.storage.Storage` walks folders, transfers, refreshes the
credentials and maps the local folder. A backend never imports a UI toolkit (scripts and
native apps load it) and raises :class:`StorageError` saying what went wrong.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import entry_points
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from tgzr.orgs.modules.storage.contract import Credentials, StorageType

from .stamps import Stamp, file_sha256

if TYPE_CHECKING:
    from .local_folder import LocalMarker

__all__ = [
    "BACKENDS_GROUP",
    "BrokenBackend",
    "Conflict",
    "Entry",
    "InvalidPath",
    "LocalFolderClash",
    "NoBackend",
    "NotAllowed",
    "NotConfigured",
    "NotFound",
    "StorageBackend",
    "StorageError",
    "UnknownStorage",
    "load_backends",
]

BACKENDS_GROUP = "tgzr.storage.backends"

_log = logging.getLogger(__name__)


class StorageError(Exception):
    """A storage operation failed; ``str(e)`` says what to do."""


class UnknownStorage(StorageError):
    pass


class NoBackend(StorageError):
    """No installed backend for the storage's type."""


class NotConfigured(StorageError):
    """This computer misses something (the local folder, a client field)."""


class LocalFolderClash(NotConfigured):
    """This computer's local folder of a storage is the storage itself (or inside it, or holds
    it), or belongs to another storage: pick another folder (V3-D71)."""


class NotAllowed(StorageError):
    """The caller is not granted on the storage."""


class NotFound(StorageError):
    pass


class InvalidPath(StorageError):
    pass


class Conflict(StorageError):
    """A pull or push would overwrite files changed on the other side (or never copied by tgzr
    and different): ``paths`` lists them. Ask, then copy again with ``force=True``."""

    def __init__(self, message: str, paths: list[str]) -> None:
        super().__init__(message)
        self.paths = paths


@dataclass(frozen=True)
class Entry:
    """A file or a folder in a storage: its storage path, size (files) and time of change."""

    path: str
    is_dir: bool
    size: int = 0
    modified: datetime | None = None

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1]


class StorageBackend:
    """A storage type's operations. Subclasses set ``type`` and implement the primitives.

    Built once per :class:`tgzr.libs.storage.Storage` (and again when its credentials are
    renewed) with the storage's validated configuration (``type.config``), the credentials the
    org issued, and this computer's ``type.client`` model.
    """

    type: ClassVar[StorageType]
    hash_kind: ClassVar[str] = "sha256"  # the form of content_hash (local hashes are cached by it)

    def __init__(self, config: Any, credentials: Credentials, client: Any) -> None:
        self.config = config
        self.credentials = credentials
        self.client = client

    def stat(self, path: str) -> Entry | None:
        """The file or folder at ``path``, or None."""
        raise NotImplementedError

    def list(self, path: str) -> list[Entry]:
        """The children of the folder at ``path``; :class:`NotFound` when there is none."""
        raise NotImplementedError

    def download(self, path: str, dest: Path) -> None:
        """Write the file at ``path`` to ``dest`` (its folder exists)."""
        raise NotImplementedError

    def upload(self, src: Path, path: str, stamp: Stamp) -> Entry:
        """Write ``src`` to the file at ``path``, making its folders, with its ``stamp`` (object
        metadata, or a sidecar: :mod:`tgzr.libs.storage.stamps`). Returns the file as stored."""
        raise NotImplementedError

    def read_stamp(self, path: str) -> Stamp | None:
        """The stamp of the file at ``path``: None when it has none, or when it was changed
        since by something other than tgzr."""
        raise NotImplementedError

    def content_hash(self, src: Path) -> str:
        """The hash of a local file in the form this backend stamps (``hash_kind``)."""
        return file_sha256(src)

    def same_content(self, local_hash: str, stamp_hash: str) -> bool:
        return local_hash == stamp_hash

    def make_folder(self, path: str) -> None:
        """Make the folder at ``path`` and its parents (no error when it exists)."""
        raise NotImplementedError

    def delete(self, path: str) -> None:
        """Delete the file, or the folder with its content, at ``path``."""
        raise NotImplementedError

    def local_folder_problem(self, local: Path, marker: LocalMarker) -> str | None:
        """Why this storage sees the local folder ``local`` (whose marker is ``marker``, at
        ``.tgzr/local_folder.json``), or None. Pulls and pushes would copy files onto themselves.
        The default cannot tell: None. Called with the backend built, before any operation."""
        return None

    def close(self) -> None:
        """Release connections (called when the backend is replaced or the storage closed)."""


@dataclass(frozen=True)
class BrokenBackend:
    """An entry point that did not load: its name and why."""

    entry_point: str
    error: str


def load_backends() -> tuple[dict[str, type[StorageBackend]], list[BrokenBackend]]:
    """Every installed backend (group ``tgzr.storage.backends``) by type name; a backend that
    fails to load, or gives a type another one gives, is listed with its reason and the others
    still load."""
    found: dict[str, type[StorageBackend]] = {}
    broken: list[BrokenBackend] = []
    for ep in sorted(entry_points(group=BACKENDS_GROUP), key=lambda e: e.name):
        try:
            cls = ep.load()
            if not (isinstance(cls, type) and issubclass(cls, StorageBackend)):
                raise TypeError(f"{ep.value} is not a StorageBackend subclass")
            storage_type = getattr(cls, "type", None)
            if not isinstance(storage_type, StorageType):
                raise TypeError(f"{ep.value} has no type (a StorageType)")
            if storage_type.name in found:
                raise TypeError(f"another backend already provides {storage_type.name!r}")
        except Exception as e:  # noqa: BLE001 - one broken backend never hides the others
            _log.warning("storage backend %s: %s", ep.name, e)
            broken.append(BrokenBackend(ep.name, f"{type(e).__name__}: {e}"))
            continue
        found[storage_type.name] = cls
    return found, broken
