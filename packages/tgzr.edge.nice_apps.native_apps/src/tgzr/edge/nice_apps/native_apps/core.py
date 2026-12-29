"""One :class:`~tgzr.libs.native_apps.NativeApps` per client (its org), built from the app
context: the session reads the settings, the agent starts the runs, Native Apps' folder in the
home keeps the configuration and the environments."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from tgzr.libs.native_apps import NativeAppError, NativeApps, native_apps_folder

__all__ = ["NoHome", "install", "native_apps_of", "reset", "started_message"]

_cores: dict[int, tuple[Any, NativeApps]] = {}


class NoHome(NativeAppError):
    """The client has no tgzr home (or no session): nothing to configure or run."""


def native_apps_of(context: Any) -> NativeApps:
    """The client's :class:`NativeApps` (``context``: an ``AppContext`` or ``ActionCtx.app``)."""
    rt = context.runtime
    cached = _cores.get(id(rt))
    if cached is not None and cached[0] is rt:
        return cached[1]
    # The computer's: where a program is installed is nobody's own.
    apps_dir: Path | None = rt.computer_apps_dir()
    if apps_dir is None:
        raise NoHome("this client has no tgzr home: Native Apps cannot keep its configuration")
    if rt.session is None:
        raise NoHome("this client is not signed in to its org")
    runner = rt.agent.client if rt.agent is not None else None
    core = NativeApps(rt.org_url, native_apps_folder(apps_dir), session=rt.session, runner=runner)
    _cores[id(rt)] = (rt, core)
    return core


def reset() -> None:
    """Forget every client's instance (tests)."""
    _cores.clear()


def install(context: Any, core: NativeApps) -> None:
    """Use ``core`` for this client (tests: fake plugins, a local index)."""
    _cores[id(context.runtime)] = (context.runtime, core)


def started_message(record: dict[str, Any], title: str, where: str) -> tuple[str, Literal["positive", "info"]]:
    """What to tell after a run started (text, notification type): editable packages are
    always said, since the run does not use what the org's settings ask for."""
    editable = (record.get("label") or {}).get("editable")
    if editable:
        return f"{title} started in {where} with editable packages: {editable} (this computer only)", "info"
    return f"{title} started in {where}", "positive"
