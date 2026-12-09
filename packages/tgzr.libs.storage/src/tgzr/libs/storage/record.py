"""This computer's record of each file's state at its last pull or push (SQLite).

``<apps/storage>/sync.sqlite``, shared by every process of this computer that uses the storages
(the Storage app, scripts, native apps): SQLite serializes the writers. A file's status compares
what is there now with the record:

=================  =============================================================
``in_sync``        neither side changed since the last copy
``changed_here``   only the local file changed: push it
``changed_there``  only the storage's file changed: pull it
``conflict``       both changed
``unknown``        both exist, never copied by tgzr from here (Details compares)
=================  =============================================================

Sizes and times only: reading the record costs a local ``stat`` per file and no request. The
record also caches local content hashes (by size and time), which comparing needs.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .plugin import Entry
from .stamps import now, same_second

__all__ = ["STATUSES", "Record", "Recorded", "Status"]

Status = str  # one of STATUSES
STATUSES = ("in_sync", "changed_here", "changed_there", "conflict", "unknown")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    storage TEXT NOT NULL,        -- the storage's id (a name can be reused)
    path TEXT NOT NULL,           -- the storage path
    local_root TEXT NOT NULL,     -- the local folder then: another one has no record
    local_size INTEGER NOT NULL,
    local_mtime_ns INTEGER NOT NULL,
    remote_size INTEGER NOT NULL,
    remote_modified INTEGER,      -- whole seconds (listings give seconds)
    copied TEXT NOT NULL,         -- pull or push
    copied_at TEXT NOT NULL,
    PRIMARY KEY (storage, path)
);
CREATE TABLE IF NOT EXISTS hashes (
    file TEXT NOT NULL,           -- an absolute local path
    kind TEXT NOT NULL,           -- the backend's hash form
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    hash TEXT NOT NULL,
    PRIMARY KEY (file, kind)
);
"""


@dataclass(frozen=True)
class Recorded:
    local_size: int
    local_mtime_ns: int
    remote_size: int
    remote_modified: int | None
    copied: str
    copied_at: str


class Record:
    """The record of storage ``storage_id`` whose local folder is ``local_root``."""

    def __init__(self, db: Path, storage_id: str, local_root: Path) -> None:
        self.db = db
        self.storage_id = storage_id
        self.local_root = str(local_root)
        db.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.db, timeout=30)) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            with conn:  # one transaction
                yield conn

    # -- records ---------------------------------------------------------------------------

    def get(self, paths: Iterable[str]) -> dict[str, Recorded]:
        wanted = list(paths)
        found: dict[str, Recorded] = {}
        with self._connect() as conn:
            for start in range(0, len(wanted), 500):
                batch = wanted[start : start + 500]
                marks = ",".join("?" * len(batch))
                rows = conn.execute(
                    "SELECT path, local_size, local_mtime_ns, remote_size, remote_modified, copied, copied_at "
                    f"FROM files WHERE storage = ? AND local_root = ? AND path IN ({marks})",
                    [self.storage_id, self.local_root, *batch],
                )
                for path, *values in rows:
                    found[path] = Recorded(*values)
        return found

    def put(self, path: str, local: Path, entry: Entry, copied: str) -> None:
        """Record ``path`` as just copied (``pull`` or ``push``): ``local`` and ``entry`` are
        the two sides now."""
        st = local.stat()
        modified = int(entry.modified.timestamp()) if entry.modified else None
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    self.storage_id,
                    path,
                    self.local_root,
                    st.st_size,
                    st.st_mtime_ns,
                    entry.size,
                    modified,
                    copied,
                    now().isoformat(),
                ],
            )

    def forget(self, path: str) -> None:
        """Forget ``path`` and every file under it (deleted from the storage)."""
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM files WHERE storage = ? AND (path = ? OR path LIKE ? ESCAPE '\\')",
                [self.storage_id, path, _like_prefix(path)],
            )

    # -- status ----------------------------------------------------------------------------

    @staticmethod
    def status(recorded: Recorded | None, local: Path, entry: Entry) -> Status:
        """The status of a file that exists on both sides."""
        if recorded is None:
            return "unknown"
        st = local.stat()
        here = (st.st_size, st.st_mtime_ns) != (recorded.local_size, recorded.local_mtime_ns)
        there = entry.size != recorded.remote_size or not same_second(recorded.remote_modified, entry.modified)
        if here and there:
            return "conflict"
        return "changed_here" if here else "changed_there" if there else "in_sync"

    # -- local hashes ----------------------------------------------------------------------

    def local_hash(self, file: Path, kind: str, compute: Callable[[Path], str]) -> str:
        """``compute(file)``, cached while the file's size and time stay the same."""
        st = file.stat()
        key = str(file.resolve())
        with self._connect() as conn:
            row = conn.execute(
                "SELECT hash FROM hashes WHERE file = ? AND kind = ? AND size = ? AND mtime_ns = ?",
                [key, kind, st.st_size, st.st_mtime_ns],
            ).fetchone()
        if row is not None:
            return row[0]
        value = compute(file)
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO hashes VALUES (?, ?, ?, ?, ?)", [key, kind, st.st_size, st.st_mtime_ns, value]
            )
        return value


def _like_prefix(path: str) -> str:
    escaped = path.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"{escaped}/%"


def recorded_at(recorded: Recorded) -> datetime:
    return datetime.fromisoformat(recorded.copied_at)
