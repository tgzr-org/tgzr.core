"""Storages on clients (V3-D63, storage.md in tgzr.pm.claude): no UI.

- :mod:`.plugin`: the backend contract (``StorageBackend``, entry point group
  ``tgzr.storage.backends``), ``Entry``, the errors;
- :mod:`.nas`: the NAS backend;
- :mod:`.config`: this computer's configuration (local folders, client fields, the keyring);
- :mod:`.local_folder`: the marker in each local folder (V3-D71);
- :mod:`.storages`: ``Storages`` and ``Storage`` (browse, create, pull, push, delete, details);
- :mod:`.stamps`: what a push records with a file in the storage (hash, pusher, time);
- :mod:`.record`: this computer's record of each file's last copy (SQLite), the statuses;
- :mod:`.service`: ``StorageService`` and the script runtime's service package.

Python 3.10 and up: native apps' scripts use it.
"""

from ._version import __version__ as __version__
from .config import ConfigFile, KeyringSecrets, MemorySecrets, SecretStore, StorageConfig, StoragesConfig
from .plugin import (
    BACKENDS_GROUP,
    BrokenBackend,
    Conflict,
    Entry,
    InvalidPath,
    LocalFolderClash,
    NoBackend,
    NotAllowed,
    NotConfigured,
    NotFound,
    StorageBackend,
    StorageError,
    UnknownStorage,
    load_backends,
)
from .record import STATUSES, Status
from .service import StorageService, storages_folder
from .stamps import Stamp
from .storages import Details, Item, Progress, Storage, Storages

__all__ = [
    "BACKENDS_GROUP",
    "BrokenBackend",
    "Conflict",
    "ConfigFile",
    "Details",
    "Entry",
    "InvalidPath",
    "Item",
    "LocalFolderClash",
    "KeyringSecrets",
    "MemorySecrets",
    "NoBackend",
    "NotAllowed",
    "NotConfigured",
    "NotFound",
    "Progress",
    "STATUSES",
    "Stamp",
    "Status",
    "SecretStore",
    "Storage",
    "StorageBackend",
    "StorageConfig",
    "StorageError",
    "StorageService",
    "Storages",
    "StoragesConfig",
    "UnknownStorage",
    "load_backends",
    "storages_folder",
]
