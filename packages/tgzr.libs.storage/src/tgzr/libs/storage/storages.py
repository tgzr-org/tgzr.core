"""Storages on a client (V3-D63): decide and run, without UI.

::

    storages = Storages(org_url, folder, session)       # folder: <the person's apps folder>/storage
    renders = storages.storage("renders")
    renders.pull("shots/sh010")                          # a folder: walked
    renders.push("shots/sh010/comp_v003.exr")
    renders.create("shots/sh020", folder=True)
    renders.delete("shots/sh010/old")

One way to decide each thing: the storage's definition and credentials come from the org (at
each ``storage()`` call, credentials again before they expire), its backend from the
installed plugins (by type), its local folder and client fields from this computer's
configuration. A missing piece is an error saying what to do.

The local folder holds a marker (:mod:`.local_folder`, V3-D71), written when it is set
(:meth:`Storages.set_local_root`) and checked when the storage opens: a local folder the storage
itself sees, or one of another storage, is refused (:class:`LocalFolderClash`).
"""

from __future__ import annotations

import tempfile
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from tgzr.orgs.contract import NoParams, ProblemError
from tgzr.orgs.modules.storage import contract
from tgzr.orgs.modules.storage.contract import Credentials, StorageRow

from .config import ConfigFile, SecretStore
from .local_folder import LocalMarker, find_marker_above, new_marker, read_marker, remove_marker, write_marker
from .paths import child, local_path, storage_path
from .plugin import (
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
from .record import Record, Recorded, Status
from .stamps import RESERVED, Stamp, now

__all__ = ["Details", "Item", "Progress", "Storage", "Storages"]

SHOWN_CONFLICTS = 5  # paths a Conflict's message names

Progress = Callable[[int, int, str], None]
"""``on_progress(done, total, path)``: files done, files to do, the storage path being done."""


@dataclass(frozen=True)
class Item:
    """A file or folder of a folder, where it is: in the storage (``entry``), on this computer
    (``local``), or both."""

    path: str
    is_dir: bool
    entry: Entry | None = None
    local: Path | None = None
    status: Status | None = None  # a file on both sides: in_sync, changed_here, ... (.record)

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1]

    @property
    def state(self) -> str:
        """What a listing shows: the status of a file on both sides, else :attr:`where`."""
        return self.status or self.where

    @property
    def where(self) -> str:
        """``"both"``, ``"storage"`` (pull it) or ``"local"`` (push it)."""
        if self.entry is not None and self.local is not None:
            return "both"
        return "storage" if self.entry is not None else "local"


@dataclass(frozen=True)
class Details:
    """One file or folder, inspected (:meth:`Storage.details`): both sides, the status, the
    last copy recorded here, and the stamp of the last push (hash, pusher's member id, time).
    ``same_content`` compares this computer's file with the stamp's hash (None: no stamp, or
    not a file on both sides)."""

    path: str
    entry: Entry | None
    local: Path | None
    status: Status | None
    recorded: Recorded | None
    stamp: Stamp | None
    same_content: bool | None


REFRESH_BEFORE = 300.0  # seconds: credentials closer to their expiry than this are renewed


def _ask(call: Callable[[], Any], name: str | None) -> Any:
    """Run an org call about storage ``name`` (None: the list), turning its refusals into
    storage errors."""
    try:
        return call()
    except ProblemError as e:
        if name is None:
            if e.status == 404:
                raise StorageError("the org has no storage module: ask an admin to install it") from None
            raise StorageError(f"the org's storages could not be read: {e}") from None
        if e.status == 403:
            raise NotAllowed(f"you may not use storage {name!r}: ask an admin to grant it to you") from None
        if e.status == 404:
            raise UnknownStorage(f"the org has no storage {name!r}") from None
        raise StorageError(f"storage {name!r}: {e}") from None


class Storages:
    """The org's storages as this computer sees them.

    ``folder`` holds this computer's configuration (``config.json``); ``session`` is an org
    session (``tgzr.orgs.connect.OrgSession``). ``backends`` (type name to class) and
    ``secrets`` (the client secrets' store) are for tests and tools: by default, the installed
    backends and the OS keyring.
    """

    def __init__(
        self,
        org_url: str,
        folder: Path,
        session: Any,
        *,
        backends: Mapping[str, type[StorageBackend]] | None = None,
        secrets: SecretStore | None = None,
    ) -> None:
        self.org_url = org_url.rstrip("/")
        self.folder = folder
        self.session = session
        self.config = ConfigFile(folder / "config.json", self.org_url, secrets)
        self.broken: list[BrokenBackend] = []
        if backends is None:
            found, self.broken = load_backends()
            backends = found
        self.backends: dict[str, type[StorageBackend]] = dict(backends)
        self._setting = threading.Lock()  # one set_local_root at a time (a double click)

    # -- definitions ------------------------------------------------------------------------

    def definitions(self) -> list[StorageRow]:
        """The org's storages (``storage:read``)."""
        return list(_ask(lambda: self.session.query(contract.storages, NoParams()), None))

    def definition(self, name: str) -> StorageRow:
        for row in self.definitions():
            if row.name == name:
                return row
        raise UnknownStorage(f"the org has no storage {name!r}")

    def backend_class(self, type_name: str) -> type[StorageBackend]:
        cls = self.backends.get(type_name)
        if cls is None:
            broken = [b for b in self.broken if b.entry_point == type_name]
            why = f" (its backend failed to load: {broken[0].error})" if broken else ""
            raise NoBackend(
                f"no backend for storage type {type_name!r} on this computer{why}: install its package "
                "(the org's module installs it in the client; restart the client)"
            )
        return cls

    def local_root(self, name: str) -> Path | None:
        root = self.config.load().of(name).local_root
        return Path(root) if root else None

    def set_local_root(self, name: str, folder: str | Path | None) -> None:
        """Set this computer's local folder of storage ``name`` (created when missing), or forget
        it (None). Refused with :class:`LocalFolderClash`, the configuration unchanged, when the
        folder is, holds or is inside another storage's local folder, or the storage sees it
        (:meth:`StorageBackend.local_folder_problem`). Writes the folder's marker (V3-D71);
        forgetting removes it. Asks the org for the storage's credentials."""
        with self._setting:
            self._set_local_root(name, folder)

    def _set_local_root(self, name: str, folder: str | Path | None) -> None:
        row = self.definition(name)
        old = self.local_root(name)
        if folder is None or str(folder) == "":
            if old is not None:
                found = read_marker(old)
                if found is not None and found.storage_id == row.id and found.org == self.org_url:
                    remove_marker(old)
            self.config.set_local_root(name, None)
            return
        local = Path(folder).expanduser()
        if not local.is_absolute():
            raise NotConfigured(f"storage {name!r}: give the whole path of a folder, not {str(folder)!r}")
        self._refuse_shared(name, row, local)
        cls = self.backend_class(row.type)
        storage_type = cls.type
        local.mkdir(parents=True, exist_ok=True)
        marker = new_marker(self.org_url, name, row.id, row.type)
        write_marker(local, marker)
        try:
            with Storage(
                self, row, cls, self._config_of(row, storage_type), self.config.client(name, storage_type.client), local
            ) as storage:
                storage.check_local_folder(marker)
        except BaseException:
            remove_marker(local)
            raise
        if old is not None and old.resolve() != local.resolve():
            found = read_marker(old)
            if found is not None and found.storage_id == row.id and found.org == self.org_url:
                remove_marker(old)
        self.config.set_local_root(name, str(local))

    def _refuse_shared(self, name: str, row: StorageRow, local: Path) -> None:
        """Refuse a folder that is, holds or is inside another storage's local folder: this
        org's (this computer's configuration), or any marker in it or above it."""
        here = local.resolve()
        for other, entry in sorted(self.config.load().storages.items()):
            if other == name or not entry.local_root:
                continue
            there = Path(entry.local_root).resolve()
            if here == there:
                how = "is"
            elif there in here.parents:
                how = "is inside"
            elif here in there.parents:
                how = "holds"
            else:
                continue
            raise LocalFolderClash(
                f"storage {name!r}: {local} {how} the local folder of storage {other!r} ({there}); "
                "pick a separate folder"
            )
        mine = LocalMarker(org=self.org_url, storage=name, storage_id=row.id, type=row.type, token="")
        found = read_marker(here)
        if found is not None and not found.same_storage(mine):
            raise LocalFolderClash(
                f"storage {name!r}: {local} is the local folder of {found.describe()} "
                f"(its {local / '.tgzr' / 'local_folder.json'}); pick another folder"
            )
        above = find_marker_above(here)
        if above is not None and not above[1].same_storage(mine):
            raise LocalFolderClash(
                f"storage {name!r}: {local} is inside {above[0]}, the local folder of {above[1].describe()}; "
                "pick a separate folder"
            )

    def _config_of(self, row: StorageRow, storage_type: Any) -> Any:
        try:
            return storage_type.config.model_validate(row.config)
        except ValidationError as e:
            raise StorageError(
                f"storage {row.name!r}: its configuration does not fit this computer's {storage_type.title} backend "
                f"({e.error_count()} problem(s)): update the backend's package"
            ) from None

    # -- a storage ---------------------------------------------------------------------------

    def storage(self, name: str) -> Storage:
        """Storage ``name``, ready for operations; checks everything it needs first."""
        row = self.definition(name)
        cls = self.backend_class(row.type)
        storage_type = cls.type
        config = self._config_of(row, storage_type)
        root = self.local_root(name)
        if root is None:
            raise NotConfigured(f"set the local folder of storage {name!r} on this computer (Storage > {name})")
        client = self.config.client(name, storage_type.client)
        return Storage(self, row, cls, config, client, root)

    def credentials(self, name: str) -> Credentials:
        return _ask(lambda: self.session.query(contract.credentials, {"name": name}), name)


class Storage:
    """One storage, for the operations of :class:`Storages.storage`'s caller. Close it (or
    use it as a context manager) to release the backend's connections."""

    def __init__(
        self,
        storages: Storages,
        row: StorageRow,
        backend_class: type[StorageBackend],
        config: Any,
        client: Any,
        local_root: Path,
    ) -> None:
        self.storages = storages
        self.name = row.name
        self.row = row
        self.local_root = local_root
        self._class = backend_class
        self._config = config
        self._client = client
        self._backend: StorageBackend | None = None
        self._credentials: Credentials | None = None
        self._checked = False  # the local folder (V3-D71), at the first backend
        self.record = Record(storages.folder / "sync.sqlite", row.id, local_root)

    def __enter__(self) -> Storage:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._backend is not None:
            self._backend.close()
            self._backend = None

    @property
    def backend(self) -> StorageBackend:
        """The backend, built again with new credentials when they are about to expire."""
        creds = self._credentials
        if self._backend is None or creds is None or creds.expires_within(REFRESH_BEFORE):
            self.close()
            self._credentials = self.storages.credentials(self.name)
            self._backend = self._class(self._config, self._credentials, self._client)
            if not self._checked:
                try:
                    self.check_local_folder()
                except BaseException:
                    self.close()
                    raise
        return self._backend

    def check_local_folder(self, marker: LocalMarker | None = None) -> None:
        """Refuse a local folder of another storage, or one this storage sees
        (:class:`LocalFolderClash`; the marker stays). Without ``marker``, the folder's own;
        a folder without one (created when missing) gets one."""
        self._checked = True
        if marker is None:
            row = self.row
            mine = new_marker(self.storages.org_url, row.name, row.id, row.type)
            found = read_marker(self.local_root)
            if found is None:
                write_marker(self.local_root, mine)
                found = mine
            elif not found.same_storage(mine):
                raise LocalFolderClash(
                    f"storage {self.name!r}: its local folder {self.local_root} is the local folder of "
                    f"{found.describe()}; set another one (Storage > {self.name})"
                )
            marker = found
        problem = self.backend.local_folder_problem(self.local_root, marker)
        if problem:
            raise LocalFolderClash(
                f"storage {self.name!r}: {problem}; pulls and pushes would copy files onto themselves. "
                f"Set a local folder on this computer, outside the storage (Storage > {self.name})"
            )

    @property
    def member_id(self) -> str | None:
        """Who this computer pushes as (the org's opaque member id): the credentials say."""
        _ = self.backend
        return self._credentials.member_id if self._credentials is not None else None

    # -- operations ----------------------------------------------------------------------------

    def stat(self, path: str) -> Entry | None:
        return self.backend.stat(storage_path(path))

    def browse(self, path: str = "") -> list[Item]:
        """A folder's content in the storage and in the local folder together: folders first,
        then by name. A folder only on this computer lists its local content."""
        p = storage_path(path)
        local = local_path(self.local_root, p)
        try:
            entries = self.backend.list(p)
        except NotFound:
            if not local.is_dir():
                raise NotFound(f"no folder {p!r} in storage {self.name!r} nor on this computer") from None
            entries = []
        items: dict[str, Item] = {e.name: Item(e.path, e.is_dir, entry=e) for e in entries}
        both: list[tuple[str, Path, Entry]] = []
        if local.is_dir():
            for c in local.iterdir():
                if c.name == RESERVED:
                    continue
                known = items.get(c.name)
                if known is not None and known.entry is not None:
                    items[c.name] = Item(known.path, known.is_dir, entry=known.entry, local=c)
                    if not known.is_dir and c.is_file():
                        both.append((c.name, c, known.entry))
                else:
                    items[c.name] = Item(child(p, c.name), c.is_dir(), local=c)
        recorded = self.record.get(e.path for _, _, e in both)
        for name, c, e in both:
            items[name] = Item(e.path, False, entry=e, local=c, status=Record.status(recorded.get(e.path), c, e))
        return sorted(items.values(), key=lambda i: (not i.is_dir, i.name.lower()))

    def details(self, path: str) -> Details:
        """A file or folder inspected: reads its stamp (one request, or a sidecar) and, for a
        file on both sides, hashes the local file (cached) to compare."""
        p = _named(path)
        entry = self.backend.stat(p)
        local: Path | None = local_path(self.local_root, p)
        if not local.exists():
            local = None
        if entry is None and local is None:
            raise NotFound(f"no file or folder {p!r} in storage {self.name!r} nor on this computer")
        if (entry is not None and entry.is_dir) or (local is not None and local.is_dir()):
            return Details(p, entry, local, None, None, None, None)
        recorded = self.record.get([p]).get(p)
        stamp = self.backend.read_stamp(p) if entry is not None else None
        status = Record.status(recorded, local, entry) if entry is not None and local is not None else None
        same = None
        if stamp is not None and local is not None:
            same = self.backend.same_content(self._local_hash(local), stamp.hash)
        return Details(p, entry, local, status, recorded, stamp, same)

    def list(self, path: str = "") -> list[Entry]:
        """The children of a folder of the storage."""
        return self.backend.list(storage_path(path))

    def create(self, path: str, *, folder: bool = False) -> None:
        """Make an empty file, or a folder, in the storage (not on this computer)."""
        p = _named(path)
        backend = self.backend
        if folder:
            backend.make_folder(p)
            return
        if backend.stat(p) is not None:
            raise StorageError(f"{p!r} exists in storage {self.name!r}")
        with tempfile.TemporaryDirectory(prefix="tgzr-storage-") as tmp:
            empty = Path(tmp) / "empty"
            empty.touch()
            backend.upload(empty, p, Stamp(backend.content_hash(empty), self.member_id, now()))

    def delete(self, path: str) -> None:
        """Delete a file, or a folder with its content, in the storage (the local copy stays)."""
        p = _named(path)
        self.backend.delete(p)
        self.record.forget(p)

    def pull(self, path: str = "", *, force: bool = False, on_progress: Progress | None = None) -> list[str]:
        """Copy a file, or a folder with its content, from the storage to the local folder.
        Files in sync are skipped. Raises :class:`Conflict` (nothing copied) when a local file
        changed since its last copy, or was never copied by tgzr and differs; ``force``
        overwrites them. Returns the storage paths of the files copied."""
        p = storage_path(path)
        entry = self.backend.stat(p) if p else Entry(path="", is_dir=True)
        if entry is None:
            raise NotFound(f"no file or folder {p!r} in storage {self.name!r}")
        if entry.is_dir:
            files, folders = self._walk_remote(p)
            for f in [p, *folders]:  # empty folders too
                local_path(self.local_root, f).mkdir(parents=True, exist_ok=True)
        else:
            files = [entry]
        recorded = self.record.get(e.path for e in files)
        todo: list[Entry] = []
        conflicts: list[str] = []
        for e in files:
            local = local_path(self.local_root, e.path)
            if not local.is_file():
                todo.append(e)
                continue
            status = Record.status(recorded.get(e.path), local, e)
            if status == "changed_there":
                todo.append(e)
            elif status == "unknown" and self._same(e.path, local):
                self.record.put(e.path, local, e, "pull")  # the same content: copied, in effect
            elif status != "in_sync":
                conflicts.append(e.path)
                if force:
                    todo.append(e)
        self._refuse(conflicts, force, "pull", "changed on this computer")
        for done, e in enumerate(todo):
            if on_progress:
                on_progress(done, len(todo), e.path)
            dest = local_path(self.local_root, e.path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            self.backend.download(e.path, dest)
            self.record.put(e.path, dest, e, "pull")
        if on_progress:
            on_progress(len(todo), len(todo), "")
        return [e.path for e in todo]

    def push(self, path: str = "", *, force: bool = False, on_progress: Progress | None = None) -> list[str]:
        """Copy a file, or a folder with its content, from the local folder to the storage,
        each file stamped (hash, who pushed, when). Files in sync are skipped. Raises
        :class:`Conflict` (nothing copied) when a storage file changed since its last copy, or
        was never copied by tgzr from here and differs; ``force`` overwrites them. Returns the
        storage paths of the files copied."""
        p = storage_path(path)
        src = local_path(self.local_root, p)
        if not src.exists():
            raise NotFound(f"no file or folder {src} on this computer")
        if src.is_dir():
            files, folders = self._walk_local(p)
            try:
                remote = {e.path: e for e in self._walk_remote(p)[0]}
            except NotFound:
                remote = {}
            for f in [p, *folders] if p else folders:  # empty folders too
                self.backend.make_folder(f)
        else:
            files = [p]
            found = self.backend.stat(p)
            remote = {p: found} if found is not None else {}
        recorded = self.record.get(f for f in files if f in remote)
        todo: list[str] = []
        conflicts: list[str] = []
        for f in files:
            e = remote.get(f)
            local = local_path(self.local_root, f)
            if e is None or e.is_dir:
                todo.append(f)
                continue
            status = Record.status(recorded.get(f), local, e)
            if status == "changed_here":
                todo.append(f)
            elif status == "unknown" and self._same(f, local):
                self.record.put(f, local, e, "push")
            elif status != "in_sync":
                conflicts.append(f)
                if force:
                    todo.append(f)
        self._refuse(conflicts, force, "push", f"changed in storage {self.name!r}")
        member = self.member_id
        for done, f in enumerate(todo):
            if on_progress:
                on_progress(done, len(todo), f)
            local = local_path(self.local_root, f)
            stamp = Stamp(self._local_hash(local), member, now())
            stored = self.backend.upload(local, f, stamp)
            self.record.put(f, local, stored, "push")
        if on_progress:
            on_progress(len(todo), len(todo), "")
        return todo

    def _local_hash(self, local: Path) -> str:
        backend = self.backend
        return self.record.local_hash(local, backend.hash_kind, backend.content_hash)

    def _same(self, path: str, local: Path) -> bool:
        """A file tgzr never copied from here: the same content on both sides (by its stamp)."""
        stamp = self.backend.read_stamp(path)
        return stamp is not None and self.backend.same_content(self._local_hash(local), stamp.hash)

    def _refuse(self, conflicts: list[str], force: bool, what: str, changed: str) -> None:
        if not conflicts or force:
            return
        shown = ", ".join(conflicts[:SHOWN_CONFLICTS]) + (", ..." if len(conflicts) > SHOWN_CONFLICTS else "")
        raise Conflict(
            f"{len(conflicts)} file(s) would be overwritten: {changed} since their last copy, or never copied "
            f"by tgzr from here and different ({shown}). Nothing was copied: {what} again with force to "
            "overwrite them.",
            conflicts,
        )

    # -- walking -------------------------------------------------------------------------------

    def _walk_remote(self, folder: str) -> tuple[list[Entry], list[str]]:
        files: list[Entry] = []
        folders: list[str] = []
        todo = [folder]
        while todo:
            for e in self.backend.list(todo.pop()):
                if e.is_dir:
                    folders.append(e.path)
                    todo.append(e.path)
                else:
                    files.append(e)
        return sorted(files, key=lambda e: e.path), sorted(folders)

    def _walk_local(self, folder: str) -> tuple[list[str], list[str]]:
        files: list[str] = []
        folders: list[str] = []
        root = local_path(self.local_root, folder)
        for p in sorted(root.rglob("*")):
            if RESERVED in p.relative_to(root).parts:
                continue
            rel = child(folder, p.relative_to(root).as_posix())
            (folders if p.is_dir() else files).append(rel)
        return files, folders


def _named(path: str) -> str:
    p = storage_path(path)
    if not p:
        raise InvalidPath("name a file or folder inside the storage, not its root")
    return p
