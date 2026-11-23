"""UI environments (requirements-and-environments.md "UI environments", V3-D22).

An org client's environment is a lock-hash environment of the same store.
The agent keeps, per org, in ``<home>/agent/ui/<org slug>.json``:

* ``current``: the UI lock hash the client starts from;
* ``previous``: the one before (the fallback);
* ``failing``: hashes that failed to start (never proposed again);
* ``pending``: a UI lock built in the background (first sign-in, update
  check prefetch) and offered to the client; it becomes ``current`` only when
  accepted, so a sign-in never forces a rebuild and restart.

This is V2's ``current / previous-working / N_failing`` chain keyed by hash.
Starting falls back once to ``previous`` when ``current`` fails, and marks
the failing hash (from V2 ``launcher/core.py``). Spawning the client process
itself (``python -m tgzr.edge.nice_client``) is the desktop's managed clients,
milestone M5: :meth:`UiEnvironments.start` takes the starter as a callable.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, TypeVar

from filelock import FileLock
from tgzr.edge.home_manager import org_slug
from tgzr.edge.home_manager.home import read_json, write_json

from .store import BuildRequest, EnvInfo, EnvStore, Progress

__all__ = ["ClientStartFailed", "UiChain", "UiEnvironments"]

T = TypeVar("T")


class ClientStartFailed(Exception):
    """Raised by a starter when the client did not start from an environment."""


@dataclass
class UiChain:
    current: str | None = None
    previous: str | None = None
    failing: list[str] = field(default_factory=list[str])
    pending: str | None = None

    def protected(self) -> set[str]:
        """What GC must keep: the current and previous UI environments (and one being offered)."""
        return {h for h in (self.current, self.previous, self.pending) if h}


class UiEnvironments:
    def __init__(self, folder: Path, store: EnvStore) -> None:
        self.folder = folder
        self.store = store
        self._threads: dict[str, threading.Thread] = {}

    def _file(self, org: str) -> Path:
        return self.folder / f"{org_slug(org)}.json"

    def _lock(self, org: str) -> FileLock:
        self.folder.mkdir(parents=True, exist_ok=True)
        return FileLock(str(self._file(org)) + ".lock")

    def chain(self, org: str) -> UiChain:
        try:
            data: Any = read_json(self._file(org))
        except ValueError:
            data = None
        if not isinstance(data, dict):
            return UiChain()
        return UiChain(
            current=data.get("current"),
            previous=data.get("previous"),
            failing=list(data.get("failing") or []),
            pending=data.get("pending"),
        )

    def _save(self, org: str, chain: UiChain) -> None:
        write_json(self._file(org), {"org": org, **asdict(chain)})

    def protected(self) -> set[str]:
        keep: set[str] = set()
        if self.folder.is_dir():
            for f in self.folder.glob("*.json"):
                data: Any = read_json(f)
                if isinstance(data, dict) and data.get("org"):
                    keep |= self.chain(str(data["org"])).protected()
        return keep

    # -- changing the chain -----------------------------------------------------

    def set_current(self, org: str, req: BuildRequest, progress: Progress = lambda _m: None) -> EnvInfo:
        """Build ``req`` and make it current now (no client is running yet: the
        client alone before sign-in, or the very first start)."""
        info = self.store.ensure(req, progress)
        with self._lock(org):
            chain = self.chain(org)
            if chain.current != req.lock_hash:
                chain.previous, chain.current = chain.current, req.lock_hash
            if chain.pending == req.lock_hash:
                chain.pending = None
            self._save(org, chain)
        return info

    def prefetch(self, org: str, req: BuildRequest, progress: Progress = lambda _m: None) -> EnvInfo | None:
        """Build ``req`` and offer it (``pending``) without touching ``current``.
        Returns ``None`` when nothing is to be offered (already current, or known failing)."""
        chain = self.chain(org)
        if req.lock_hash == chain.current or req.lock_hash in chain.failing:
            return None
        info = self.store.ensure(req, progress)
        with self._lock(org):
            chain = self.chain(org)
            chain.pending = req.lock_hash
            self._save(org, chain)
        return info

    def prefetch_in_background(
        self, org: str, req: BuildRequest, on_done: Callable[[EnvInfo | None, Exception | None], None] | None = None
    ) -> threading.Thread:
        """:meth:`prefetch` in a thread: at first sign-in, and on every update check."""

        def work() -> None:
            try:
                info = self.prefetch(org, req)
            except Exception as e:  # noqa: BLE001 - reported to on_done
                if on_done:
                    on_done(None, e)
                return
            if on_done:
                on_done(info, None)

        thread = threading.Thread(target=work, name=f"ui-prefetch-{org_slug(org)}", daemon=True)
        self._threads[org] = thread
        thread.start()
        return thread

    def accept_pending(self, org: str) -> str | None:
        """The user accepted the offer: ``pending`` becomes current for the next start."""
        with self._lock(org):
            chain = self.chain(org)
            if not chain.pending:
                return None
            chain.previous, chain.current, chain.pending = chain.current, chain.pending, None
            self._save(org, chain)
            return chain.current

    def mark_failing(self, org: str, lock_hash: str) -> None:
        with self._lock(org):
            chain = self.chain(org)
            if lock_hash not in chain.failing:
                chain.failing.append(lock_hash)
            if chain.current == lock_hash:
                chain.current, chain.previous = chain.previous, None
            if chain.pending == lock_hash:
                chain.pending = None
            self._save(org, chain)

    # -- starting ---------------------------------------------------------------

    def start(self, org: str, starter: Callable[[EnvInfo], T]) -> tuple[T, bool]:
        """Start the client from the current UI environment; on
        :class:`ClientStartFailed` mark it failing and fall back once to the
        previous one. Returns ``(starter's result, fell_back)``."""
        chain = self.chain(org)
        if not chain.current:
            raise ClientStartFailed(f"{org} has no UI environment yet")
        info = self.store.get(chain.current)
        try:
            if info is None or not info.ready:
                raise ClientStartFailed(f"the UI environment {chain.current[:12]} is not built")
            return starter(info), False
        except ClientStartFailed as first:
            failed = chain.current
            previous = chain.previous
            self.mark_failing(org, failed)
            if not previous:
                raise ClientStartFailed(f"{first}; there is no previous UI environment to go back to") from first
            back = self.store.get(previous)
            if back is None or not back.ready:
                raise ClientStartFailed(f"{first}; the previous UI environment is gone") from first
            try:
                return starter(back), True
            except ClientStartFailed as second:
                self.mark_failing(org, previous)
                raise ClientStartFailed(f"{first}; the previous UI environment failed too: {second}") from second
