"""User documents (D62): named JSON documents an app keeps for its user.

An app declares a document with a pydantic model and reads or writes it::

    class Prefs(BaseModel):
        sort: str = "date"

    prefs = app.document("prefs", Prefs)     # at module level, like the decorators

    value = prefs.load()                     # the defaults until something is saved
    prefs.save(value.model_copy(update={"sort": "title"}))
    prefs.delete()                           # back to the defaults
    prefs.on_change(lambda value: ...)       # another machine changed it

**Local first.** A document is a file in the app's folder of the person signed in,
``<home>/orgs/<org>/people/<person>/apps/<app>/documents/<name>.json``: people who share
a home have their own (in memory while nobody is signed in). ``load`` and ``save`` only touch that file, so they
work offline and never wait for the org.

**Synced with the org.** :class:`DocumentSync` keeps the files in step with the
org's built-in ``user_documents`` module, where a document is identified by
(member, app, name): at start once signed in, and a moment after each change.
Each document has a revision, counted by the org:

* changed here only: pushed;
* changed on the org (another machine): pulled, and ``on_change`` is called;
* changed on both sides: **the org wins**, the local change is dropped.

A deleted document leaves a tombstone file until the org knows, so the sync
does not bring it back. With the org unreachable, or without a session,
documents simply stay local until the next sync.

**Live push (client API 3).** :class:`DocumentPush` follows the org's event
stream (``GET /events/stream`` filtered to ``user_documents.Document``; the
org delivers a member only their own documents' events, access object
``user:<member>``) and asks for a sync when one changes: another machine's
change arrives within seconds instead of at the next start.
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import tempfile
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Generic, TypeVar

from pydantic import BaseModel, ValidationError
from tgzr.edge.nice_client.session import NotSignedIn, OrgUnavailable, QueryFailed
from tgzr.orgs.contract.builtins import user_documents as contract

if TYPE_CHECKING:
    from tgzr.edge.nice_client.apps import NiceApp

__all__ = ["DocumentInvalid", "DocumentPush", "DocumentStore", "DocumentSync", "SyncReport", "UserDocument"]

log = logging.getLogger("tgzr.edge.nice_client.user_documents")

M = TypeVar("M", bound=BaseModel)
Key = tuple[str, str]  # (app name, document name)

DOCUMENTS_DIR = "documents"
STREAM_TYPE = "user_documents.Document"  # the SSE push follows this stream type


class DocumentInvalid(ValueError):
    """The stored document cannot be read: its file is damaged, or its content
    does not fit the model (e.g. saved by another version of the app).
    ``delete()`` it to start again from the defaults."""


@dataclass(frozen=True)
class Stored:
    """One document as kept locally."""

    content: dict[str, Any] | None  # None: deleted
    deleted: bool = False
    revision: int | None = None  # the org's revision this copy is based on; None: the org never had it
    dirty: bool = False  # changed here since that revision

    def to_json(self) -> dict[str, Any]:
        return {
            "content": self.content,
            "deleted": self.deleted,
            "sync": {"revision": self.revision, "dirty": self.dirty},
        }

    @classmethod
    def from_json(cls, data: Any) -> Stored:
        try:
            content, deleted, sync = data["content"], data["deleted"], data["sync"]
            revision, dirty = sync["revision"], sync["dirty"]
        except (KeyError, TypeError) as e:
            raise ValueError(f"not a user document file (missing {e})") from None
        if (
            not (content is None or isinstance(content, dict))
            or not isinstance(deleted, bool)
            or not (revision is None or isinstance(revision, int))
            or not isinstance(dirty, bool)
        ):
            raise ValueError("not a user document file (wrong types)")
        return cls(content, deleted, revision, dirty)


class DocumentStore:
    """The local documents of every app: files under ``root`` (the org's
    ``apps`` folder), or kept in memory when there is no home (tests)."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root is not None else None
        self._memory: dict[Key, Stored] = {}
        self._lock = threading.RLock()
        # Called after a local change (save, delete): the sync follows it.
        self.on_local_change: Callable[[], None] | None = None

    def open(self, root: Path) -> None:
        """Keep the documents under ``root`` from now on."""
        self.root = Path(root)

    def path(self, key: Key) -> Path | None:
        return None if self.root is None else self.root / key[0] / DOCUMENTS_DIR / f"{key[1]}.json"

    def read(self, key: Key) -> Stored | None:
        """``None`` when there is no such document; raises :class:`DocumentInvalid`."""
        with self._lock:
            path = self.path(key)
            if path is None:
                return self._memory.get(key)
            try:
                text = path.read_text(encoding="utf-8")
            except FileNotFoundError:
                return None
            try:
                return Stored.from_json(json.loads(text))
            except ValueError as e:
                raise DocumentInvalid(f"{path}: {e}") from e

    def write(self, key: Key, stored: Stored) -> None:
        with self._lock:
            path = self.path(key)
            if path is None:
                self._memory[key] = stored
            else:
                _write_json(path, stored.to_json())

    def remove(self, key: Key) -> None:
        with self._lock:
            path = self.path(key)
            if path is None:
                self._memory.pop(key, None)
            else:
                path.unlink(missing_ok=True)

    def keys(self) -> list[Key]:
        """Every document kept locally (tombstones included)."""
        with self._lock:
            if self.root is None:
                return sorted(self._memory)
            return sorted((p.parent.parent.name, p.stem) for p in self.root.glob(f"*/{DOCUMENTS_DIR}/*.json"))

    def changed_locally(self) -> None:
        if self.on_local_change is not None:
            self.on_local_change()

    def settle(self, key: Key, pushed: Stored, revision: int) -> bool:
        """After ``pushed`` reached the org as ``revision``: record it, unless
        the document changed again meanwhile (it then stays dirty, on the new
        revision). Returns whether it is in sync now."""
        with self._lock:
            try:
                current = self.read(key)
            except DocumentInvalid:
                current = None
            if current is None:
                return True
            same = (current.content, current.deleted) == (pushed.content, pushed.deleted)
            self.write(key, replace(current, revision=revision, dirty=not same))
            return same


def _write_json(path: Path, data: Any) -> None:
    """Atomic: a reader never sees a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class UserDocument(Generic[M]):
    """One named document of one app, read and written as ``model``. Made by
    :meth:`NiceApp.document <tgzr.edge.nice_client.apps.NiceApp.document>`."""

    def __init__(self, app_name: str, name: str, model: type[M], store: Callable[[], DocumentStore]) -> None:
        self.app_name = app_name
        self.name = name
        self.model = model
        self._store = store  # resolved at each use: the app is bound to a client after its documents are declared
        self._listeners: list[Callable[[M], Any]] = []

    def __repr__(self) -> str:
        return f"UserDocument({self.app_name!r}, {self.name!r}, {self.model.__name__})"

    @property
    def key(self) -> Key:
        return (self.app_name, self.name)

    def exists(self) -> bool:
        """Whether something is saved (False once deleted). Raises :class:`DocumentInvalid`."""
        stored = self._store().read(self.key)
        return stored is not None and not stored.deleted

    def load(self) -> M:
        """The saved document, or the model's defaults when nothing is saved
        (or it was deleted). Raises :class:`DocumentInvalid`."""
        stored = self._store().read(self.key)
        if stored is None or stored.deleted or stored.content is None:
            return self.model()
        try:
            return self.model.model_validate(stored.content)
        except ValidationError as e:
            raise DocumentInvalid(
                f"document {self.name!r} of app {self.app_name!r} does not fit {self.model.__name__}: {e}"
            ) from e

    def save(self, value: M) -> None:
        """Store ``value`` here now; the org gets it at the next sync. Only the
        values that differ from the model's defaults are stored (``load()``
        fills in the others), so a later change of a default applies to the
        documents that never set that value. Saving what is already stored
        changes nothing."""
        if not isinstance(value, self.model):
            raise TypeError(
                f"document {self.name!r} of app {self.app_name!r} takes a {self.model.__name__}, "
                f"not a {type(value).__name__}"
            )
        content = value.model_dump(mode="json", exclude_defaults=True)
        store = self._store()
        with store._lock:
            try:
                stored = store.read(self.key)
            except DocumentInvalid:
                stored = None  # replaced by a valid one
            if stored is not None and not stored.deleted and stored.content == content:
                return
            store.write(self.key, Stored(content, False, stored.revision if stored else None, True))
        store.changed_locally()

    def delete(self) -> None:
        """Forget the document: ``load()`` gives the defaults again, here now
        and on the user's other machines after the sync."""
        store = self._store()
        with store._lock:
            try:
                stored = store.read(self.key)
            except DocumentInvalid:
                store.remove(self.key)  # a damaged file: if the org has a copy, the next sync brings it
                return
            if stored is None or stored.deleted:
                return
            if stored.revision is None:
                store.remove(self.key)  # the org never had it: nothing to tell
                return
            # A tombstone: without it the next sync would bring the org's copy back.
            store.write(self.key, Stored(None, True, stored.revision, True))
        store.changed_locally()

    def on_change(self, callback: Callable[[M], Any]) -> Callable[[M], Any]:
        """Call ``callback(value)`` when a sync replaced the local document
        with the org's (``value`` is the defaults after a deletion). It runs in
        the client's event loop, outside any page: update state there, and let
        the pages follow with bindings or timers. Usable as a decorator."""
        self._listeners.append(callback)
        return callback

    def off_change(self, callback: Callable[[M], Any]) -> None:
        """Stop calling ``callback`` (does nothing if it was not registered)."""
        if callback in self._listeners:
            self._listeners.remove(callback)

    def notify(self) -> None:
        """Called by the sync after it changed the local document."""
        if not self._listeners:
            return
        try:
            value = self.load()
        except DocumentInvalid as e:
            log.warning("%r: the org's copy is not usable here: %s", self, e)
            return
        for callback in list(self._listeners):
            try:
                callback(value)
            except Exception:  # noqa: BLE001  one listener must not stop the others
                log.exception("%r: on_change callback %r failed", self, callback)


# -- sync ---------------------------------------------------------------------------


@dataclass
class SyncReport:
    """What one sync did."""

    pushed: list[Key] = field(default_factory=list)  # sent to the org (created, replaced or deleted there)
    pulled: list[Key] = field(default_factory=list)  # taken from the org
    failed: dict[Key, str] = field(default_factory=dict)  # refused by the org, left as they are
    error: str | None = None  # the sync stopped (no session, org unreachable)

    @property
    def ok(self) -> bool:
        return self.error is None and not self.failed


class DocumentSync:
    """Keeps a :class:`DocumentStore` in step with the org's ``user_documents``
    module through the envelope API. ``session`` is a
    :class:`~tgzr.edge.nice_client.session.ClientSession`; ``apps`` the loaded apps
    (only their documents are pulled; every local document is pushed)."""

    def __init__(
        self,
        store: DocumentStore,
        session: Any,
        apps: Callable[[], Iterable[NiceApp]],
        *,
        delay: float = 2.0,
        dispatch: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        self.store = store
        self.session = session
        self.apps = apps
        self.delay = delay  # how long after a local change the sync runs (changes in between share one sync)
        self.dispatch = dispatch if dispatch is not None else (lambda fn: fn())  # runs the on_change callbacks
        self.last: SyncReport | None = None
        self._position = 0  # the org's log position of our last write: lists wait for it (read-your-writes)
        self._run_lock = threading.Lock()
        self._timer_lock = threading.Lock()
        self._timer: threading.Timer | None = None

    def request(self, delay: float | None = None) -> None:
        """Sync soon, in a background thread; requests made meanwhile share that sync."""
        with self._timer_lock:
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self.delay if delay is None else delay, self._background)
            self._timer.name = "tgzr-user-documents"
            self._timer.daemon = True
            self._timer.start()

    def cancel(self) -> None:
        with self._timer_lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None

    def _background(self) -> None:
        try:
            self.run()
        except Exception:  # noqa: BLE001  a background thread: nobody to raise to
            log.exception("user documents: the sync failed")

    def run(self) -> SyncReport:
        """Sync now and return what was done. Never raises for an unreachable
        org or a missing session: see ``SyncReport.error``."""
        with self._run_lock:
            report = SyncReport()
            try:
                self._sync(report)
            except NotSignedIn:
                report.error = "not signed in"
                log.debug("user documents: not synced (not signed in)")
            except (OrgUnavailable, QueryFailed) as e:
                report.error = str(e)
                log.warning("user documents: not synced, they stay local for now: %s", e)
            self.last = report
        for key in report.pulled:
            self._notify(key)
        return report

    def _sync(self, report: SyncReport) -> None:
        rows = self.session.q(contract.list_documents, {}, min_position=self._position or None)
        heads = {(h.app, h.name): h.model_dump() for h in rows}
        loaded = {a.name for a in self.apps()}
        local: dict[Key, Stored | None] = {}
        for key in self.store.keys():
            try:
                local[key] = self.store.read(key)
            except DocumentInvalid as e:
                log.warning("user documents: %s", e)
                local[key] = None  # the org's copy, if any, replaces it
        for key in sorted(set(local) | {k for k in heads if k[0] in loaded}):
            stored, head = local.get(key), heads.get(key)
            try:
                self._sync_one(key, stored, head, report)
            except QueryFailed as e:
                # e.g. a revision another machine just took: the next sync takes the org's.
                report.failed[key] = str(e)
                log.warning("user documents: %s/%s not synced: %s", *key, e)

    def _sync_one(self, key: Key, stored: Stored | None, head: dict[str, Any] | None, report: SyncReport) -> None:
        if head is None:
            if stored is None:
                return
            if stored.deleted:
                self.store.remove(key)  # the org does not have it: nothing left to tell
                return
            self._command(contract.create_document, {"app": key[0], "name": key[1], "content": stored.content})
            self._pushed(key, stored, 1, report)
            return
        revision = head["revision"]
        if stored is None or stored.revision is None or revision > stored.revision:
            self._pull(key, stored, head, report)
        elif revision < stored.revision:
            log.warning(
                "user documents: %s/%s is at revision %s on the org, behind this machine's %s: left as it is",
                *key,
                revision,
                stored.revision,
            )
        elif stored.dirty:
            if stored.deleted:
                if not head["deleted"]:
                    self._command(contract.delete_document, {"base_revision": revision}, head["id"])
                    revision += 1
            else:
                self._command(
                    contract.replace_document, {"base_revision": revision, "content": stored.content}, head["id"]
                )
                revision += 1
            self._pushed(key, stored, revision, report)

    def _command(self, ref: Any, payload: dict[str, Any], aggregate_id: str | None = None) -> None:
        result = self.session.c(ref, payload, aggregate_id=aggregate_id)
        self._position = max(self._position, int(result.position or 0))

    def _pushed(self, key: Key, stored: Stored, revision: int, report: SyncReport) -> None:
        report.pushed.append(key)
        if not self.store.settle(key, stored, revision):
            self.request()  # it changed again while we were pushing

    def _pull(self, key: Key, stored: Stored | None, head: dict[str, Any], report: SyncReport) -> None:
        if stored is not None and stored.dirty:
            log.warning(
                "user documents: %s/%s changed on the org too: the org's revision %s replaces the local change",
                *key,
                head["revision"],
            )
        if head["deleted"]:
            if stored is None:
                return  # nothing here to forget
            new = Stored(None, True, head["revision"], False)
        else:
            body = self.session.q(contract.get_document, {"id": head["id"]}).model_dump()
            if body["deleted"] or body["content"] is None:  # deleted (or erased) since the list
                new = Stored(None, True, body["revision"], False)
            else:
                new = Stored(body["content"], False, body["revision"], False)
        self.store.write(key, new)
        if stored is None or (stored.content, stored.deleted) != (new.content, new.deleted):
            report.pulled.append(key)

    def _notify(self, key: Key) -> None:
        for app in self.apps():
            if app.name == key[0]:
                document = app.documents.get(key[1])
                if document is not None:
                    self.dispatch(document.notify)


class DocumentPush:
    """The client's one SSE subscription to the org (V3-D45). It follows the
    ``user_documents.Document`` events, asking ``sync`` for a sync when one
    arrives (a change from another machine, or our own write coming back: the
    sync then finds nothing to do), and the stream types the apps follow
    (``@app.on_org_events``): each handler gets its events in batches (those
    received within its ``debounce``), through ``dispatch`` (the event loop).

    One background thread per signed-in session; :meth:`follow` starts or
    stops it as the session comes and goes."""

    def __init__(
        self,
        session: Any,
        sync: DocumentSync,
        *,
        delay: float = 0.3,
        handlers: Callable[[], Iterable[Any]] = list,
        dispatch: Callable[[Callable[[], None]], None] = lambda fn: fn(),
    ) -> None:
        self.session = session
        self.sync = sync
        self.delay = delay
        self.handlers = handlers  # () -> the apps' OrgEventHandler
        self.dispatch = dispatch
        self.received = 0
        self.error: str | None = None
        self._stream: Any = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._pending: dict[int, tuple[Any, list[Any], threading.Timer]] = {}  # id(handler) -> batch

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def connected(self) -> bool:
        """The org has opened the stream (it said from which position): every event from
        now on arrives. ``running`` alone may still be connecting."""
        stream = self._stream
        return stream is not None and getattr(stream, "position", None) is not None

    def follow(self, signed_in: bool) -> None:
        if signed_in:
            self.start()
        else:
            self.stop()

    def start(self) -> None:
        with self._lock:
            if self.running:
                return
            self.error = None
            self._thread = threading.Thread(target=self._run, name="tgzr-user-documents-push", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            stream, self._stream = self._stream, None
            if stream is not None:
                stream.close()

    def _run(self) -> None:
        handlers = list(self.handlers())
        types = sorted({STREAM_TYPE, *(t for h in handlers for t in h.stream_types)})
        try:
            stream = self.session.stream(stream_types=types)
            with self._lock:
                self._stream = stream
            for event in stream:
                self.received += 1
                if event.stream_type == STREAM_TYPE:
                    self.sync.request(self.delay)
                for handler in handlers:
                    if event.stream_type in handler.stream_types:
                        self._queue(handler, event)
        except Exception as e:  # noqa: BLE001 - a background thread: the sync at start still runs
            if self._stream is not None:
                self.error = str(e)
                log.warning("user documents: no live push (%s): documents sync at start and on change", e)

    def _queue(self, handler: Any, event: Any) -> None:
        """Batch ``event`` for ``handler``: delivered ``handler.debounce`` seconds after the
        first event of the batch."""
        key = id(handler)
        with self._lock:
            if key in self._pending:
                self._pending[key][1].append(event)
                return
            timer = threading.Timer(handler.debounce, self._flush, args=(key,))
            timer.daemon = True
            self._pending[key] = (handler, [event], timer)
        timer.start()

    def _flush(self, key: int) -> None:
        with self._lock:
            handler, batch, _timer = self._pending.pop(key)

        def call() -> None:
            try:
                result = handler.fn(batch)
                if inspect.isawaitable(result):
                    from nicegui import background_tasks

                    background_tasks.create(result, name="tgzr-org-events")  # type: ignore[arg-type]
            except Exception:  # noqa: BLE001 - one app's handler never stops the others
                log.exception("org events handler %r failed", getattr(handler.fn, "__qualname__", handler.fn))

        self.dispatch(call)
