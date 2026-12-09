"""One :class:`~tgzr.libs.storage.Storages` per client (its org): the client's session, the
Storage app's folder in the home for this computer's configuration."""

from __future__ import annotations

from typing import Any

from tgzr.libs.storage import StorageError, Storages, storages_folder

__all__ = ["NoHome", "install", "reset", "storages_of"]

_cores: dict[int, tuple[Any, Storages]] = {}


class NoHome(StorageError):
    """The client has no tgzr home (or no session): nothing to configure."""


def storages_of(context: Any) -> Storages:
    """The client's :class:`Storages` (``context``: an ``AppContext``)."""
    rt = context.runtime
    cached = _cores.get(id(rt))
    if cached is not None and cached[0] is rt:
        return cached[1]
    apps_dir = rt.apps_dir()
    if apps_dir is None:
        raise NoHome("this client has no tgzr home: Storage cannot keep this computer's configuration")
    if rt.session is None:
        raise NoHome("this client is not signed in to its org")
    core = Storages(rt.org_url, storages_folder(apps_dir), rt.session)
    _cores[id(rt)] = (rt, core)
    return core


def install(context: Any, core: Storages) -> None:
    """Use ``core`` for this client (tests: a fake org, fake backends)."""
    _cores[id(context.runtime)] = (context.runtime, core)


def reset() -> None:
    """Forget every client's instance (tests)."""
    _cores.clear()
