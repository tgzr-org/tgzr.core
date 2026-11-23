"""The client's shell, as apps see it: process-wide, reached through
``app.context.shell``.

* :meth:`Shell.set_launcher_app`: the app whose main page is the client's ``/``
  (by default the builtin ``apps`` app, a card per app).
* :meth:`Shell.panels`: whether the header and the drawers are open, per app,
  starting from the app's :class:`~tgzr.edge.nice_client.apps.ShellLayout` and
  kept while the process runs (one process serves one user, so every window
  shares them).

The per-window view (header, drawers, toggles) is ``ui.ShellView``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tgzr.edge.nice_client.app_manager import NiceAppManager
    from tgzr.edge.nice_client.apps import NiceApp

__all__ = ["DEFAULT_LAUNCHER", "LauncherConflict", "PanelState", "Shell", "ShellError"]

log = logging.getLogger("tgzr.edge.nice_client.shell")

DEFAULT_LAUNCHER = "apps"  # the builtin app showing a card per app


class ShellError(Exception):
    pass


class LauncherConflict(ShellError):
    """Another launcher app is already set."""


@dataclass
class PanelState:
    header: bool
    left_drawer: bool
    right_drawer: bool


class Shell:
    def __init__(self, manager: NiceAppManager) -> None:
        self._manager = manager
        self._launcher: str | None = None
        self._panels: dict[str, PanelState] = {}
        self._visited: list[str] = []  # app names, in the order of their first visit

    # -- launcher -----------------------------------------------------------

    def set_launcher_app(self, app_name: str) -> None:
        """Show ``app_name``'s main page at ``/``. Checked when ``/`` is shown
        (the app may not be loaded yet). Setting another app than the one set
        before raises :class:`LauncherConflict`."""
        if self._launcher is not None and self._launcher != app_name:
            raise LauncherConflict(f"the launcher app is already {self._launcher!r}, cannot set {app_name!r}")
        self._launcher = app_name

    @property
    def launcher_name(self) -> str:
        return self._launcher or DEFAULT_LAUNCHER

    def resolve_launcher(self) -> tuple[NiceApp, str | None]:
        """(the app shown at ``/``, why the one set cannot be used, or None)."""
        default = self._manager.get_app(DEFAULT_LAUNCHER)
        if self._launcher is None:
            return default, None
        try:
            app = self._manager.get_app(self._launcher)
        except LookupError:
            error = f"the launcher app {self._launcher!r} is not loaded"
        else:
            if "/" in app.pages:
                return app, None
            error = f"the launcher app {self._launcher!r} has no main page"
        log.error("%s: showing the default launcher", error)
        return default, error

    # -- visits -------------------------------------------------------------

    def visit(self, app: NiceApp) -> None:
        """One of ``app``'s pages is shown (in any window)."""
        if app.name not in self._visited:
            self._visited.append(app.name)

    def visited(self) -> list[NiceApp]:
        """The apps visited since the client started, in the order of their
        first visit, without the launcher app (the switcher's "Home")."""
        found = []
        for name in self._visited:
            if name == self.launcher_name:
                continue
            try:
                found.append(self._manager.get_app(name))
            except LookupError:
                continue
        return found

    # -- panels -------------------------------------------------------------

    def panels(self, app: NiceApp) -> PanelState:
        """The app's open/closed state (the view writes the user's changes into it)."""
        state = self._panels.get(app.name)
        if state is None:
            layout = app.layout
            state = PanelState(layout.header.open, layout.left_drawer.open, layout.right_drawer.open)
            self._panels[app.name] = state
        return state
