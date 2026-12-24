"""The Host service (client API 3, desktop.md "The Host service").

What a NiceApp asks of the window it runs in: notifications, the org's rail
badge, opening links, file pickers, revealing a file, the title. The builtin
``manage`` app provides it, with one implementation per window mode::

    from tgzr.edge.nice_client.host import Host

    host = app.require(Host)

    @app.page("/")
    def index() -> None:
        ui.button("Done", on_click=lambda: host.get().notify("Render done", "SH010 comp v12"))

=================  ==========================================================
``DesktopHost``    the desktop, through the agent API (``POST /clients/host``):
                   native notifications, the rail badge, native file dialogs
``BrowserHost``    browser notifications, the badge in the tab title, pickers
                   that ask for a path (a browser gives no file paths)
``HeadlessHost``   ``notify`` logs; ``pick_*``, ``open`` and ``reveal`` raise
                   :class:`HostUnavailable`
=================  ==========================================================

Apps never use pywebview or ``app.native`` (removed in client API 3).
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import webbrowser
from abc import abstractmethod
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from tgzr.edge.nice_client.services import Service

if TYPE_CHECKING:
    from tgzr.edge.nice_client.apps import NiceApp

__all__ = ["BrowserHost", "ClientHost", "DesktopHost", "HeadlessHost", "Host", "HostKind", "HostUnavailable", "Urgency"]

log = logging.getLogger("tgzr.edge.nice_client.host")

HostKind = Literal["desktop", "browser", "headless"]
Urgency = Literal["low", "normal", "high"]


class HostUnavailable(RuntimeError):
    """The window mode cannot do this (e.g. a file picker in headless mode)."""


class Host(Service):
    """The contract. ``kind`` tells which implementation answers."""

    kind: HostKind = "headless"

    @abstractmethod
    def notify(self, title: str, body: str = "", *, urgency: Urgency = "normal") -> None: ...

    @abstractmethod
    def set_badge(self, count: int | None) -> None:
        """The org's attention count on the desktop rail (None: no badge)."""

    @abstractmethod
    def open(self, target: str) -> None:
        """Open an http(s) URL or a ``tgzr://`` link."""

    @abstractmethod
    def pick_files(self, *, multiple: bool = False, filters: Sequence[str] = ()) -> list[Path]: ...

    @abstractmethod
    def pick_folder(self) -> Path | None: ...

    @abstractmethod
    def reveal(self, path: Path) -> None:
        """Show ``path`` in the file manager."""

    @abstractmethod
    def set_title(self, title: str) -> None: ...


def _check_target(target: str) -> None:
    if not target.startswith(("http://", "https://", "tgzr://")):
        raise ValueError(f"Host.open takes an http(s) URL or a tgzr:// link, not {target!r}")


def _client(app: NiceApp) -> Any:
    """The app's client runtime (``ClientRuntime``)."""
    return app.context.runtime


class HeadlessHost(Host):
    """``--no-ui``: no window. Notifications are logged."""

    kind: HostKind = "headless"

    def notify(self, title: str, body: str = "", *, urgency: Urgency = "normal") -> None:
        log.info("notification (%s): %s %s", urgency, title, body)

    def set_badge(self, count: int | None) -> None:
        log.debug("badge: %s", count)

    def _unavailable(self, what: str) -> HostUnavailable:
        return HostUnavailable(f"{what} needs a window: this client runs headless (--no-ui)")

    def open(self, target: str) -> None:
        raise self._unavailable("opening a link")

    def pick_files(self, *, multiple: bool = False, filters: Sequence[str] = ()) -> list[Path]:
        raise self._unavailable("a file picker")

    def pick_folder(self) -> Path | None:
        raise self._unavailable("a folder picker")

    def reveal(self, path: Path) -> None:
        raise self._unavailable("revealing a file")

    def set_title(self, title: str) -> None:
        log.debug("title: %s", title)


def reveal_locally(path: Path) -> None:
    """Show ``path`` in this machine's file manager."""
    path = Path(path)
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", str(path)])  # noqa: S603, S607
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])  # noqa: S603, S607
    else:
        subprocess.Popen(["xdg-open", str(path if path.is_dir() else path.parent)])  # noqa: S603, S607


class BrowserHost(Host):
    """``--window browser`` (development): the page is a browser tab."""

    kind: HostKind = "browser"

    def __init__(self, app: NiceApp) -> None:
        super().__init__(app)
        self.badge: int | None = None
        self.title = ""
        # Tests replace these: they run the JavaScript, or ask for a path, in the current page.
        self.run_js: Callable[[str], Any] = _run_js
        self.ask_path: Callable[[str], str | None] = _ask_path_unavailable

    def notify(self, title: str, body: str = "", *, urgency: Urgency = "normal") -> None:
        t, o = json.dumps(title), json.dumps({"body": body})
        self.run_js(
            f"(() => {{ const t = {t}, o = {o};"
            " if (!('Notification' in window)) return;"
            " if (Notification.permission === 'granted') { new Notification(t, o); return; }"
            " Notification.requestPermission().then(p => { if (p === 'granted') new Notification(t, o); }); })()"
        )
        _notify_in_page(title, body, urgency)

    def _apply_title(self) -> None:
        prefix = f"({self.badge}) " if self.badge else ""
        self.run_js(f"document.title = {json.dumps(prefix + (self.title or 'TGZR'))}")

    def set_badge(self, count: int | None) -> None:
        self.badge = count or None
        self._apply_title()

    def open(self, target: str) -> None:
        _check_target(target)
        if target.startswith("tgzr://"):
            webbrowser.open(target)  # the OS hands it to the desktop
        else:
            self.run_js(f"window.open({json.dumps(target)}, '_blank')")

    def pick_files(self, *, multiple: bool = False, filters: Sequence[str] = ()) -> list[Path]:
        raw = self.ask_path("files")
        if not raw:
            return []
        paths = [Path(p.strip()) for p in raw.split(os.pathsep if multiple else "\n") if p.strip()]
        return paths if multiple else paths[:1]

    def pick_folder(self) -> Path | None:
        raw = self.ask_path("folder")
        return Path(raw) if raw else None

    def reveal(self, path: Path) -> None:
        reveal_locally(path)  # the client runs on the user's machine

    def set_title(self, title: str) -> None:
        self.title = title
        self._apply_title()


class DesktopHost(Host):
    """``--window none`` with a desktop window (``TGZR_DESKTOP=1``): calls go to
    the agent (``POST /clients/host``), which forwards them to the desktop."""

    kind: HostKind = "desktop"

    def _call(self, op: str, **args: Any) -> Any:
        from tgzr.edge.agent.client import AgentError

        agent = _client(self.provider).agent
        if agent is None:
            raise HostUnavailable("the desktop is not reachable: this client was not started by the TGZR agent")
        try:
            return agent.host(op, **args)
        except AgentError as e:
            raise HostUnavailable(f"the desktop cannot do this now: {e}") from e

    def notify(self, title: str, body: str = "", *, urgency: Urgency = "normal") -> None:
        self._call("notify", title=title, body=body, urgency=urgency)

    def set_badge(self, count: int | None) -> None:
        self._call("set_badge", count=count)

    def open(self, target: str) -> None:
        _check_target(target)
        self._call("open", target=target)

    def pick_files(self, *, multiple: bool = False, filters: Sequence[str] = ()) -> list[Path]:
        return [Path(p) for p in self._call("pick_files", multiple=multiple, filters=list(filters)) or []]

    def pick_folder(self) -> Path | None:
        answer = self._call("pick_folder")
        return Path(answer) if answer else None

    def reveal(self, path: Path) -> None:
        self._call("reveal", path=str(path))

    def set_title(self, title: str) -> None:
        self._call("set_title", title=title)


HOSTS: dict[str, type[Host]] = {"desktop": DesktopHost, "browser": BrowserHost, "headless": HeadlessHost}


class ClientHost(Host):
    """What the ``manage`` app provides: the implementation for this client's
    window mode (``runtime.host_kind``), chosen when the service is built."""

    def __init__(self, app: NiceApp) -> None:
        super().__init__(app)
        self.impl: Host = HOSTS[_client(app).host_kind](app)

    @property
    def kind(self) -> HostKind:  # type: ignore[override]
        return self.impl.kind

    def notify(self, title: str, body: str = "", *, urgency: Urgency = "normal") -> None:
        """Dropped while the member silenced notifications (the user card, V3-D82)."""
        if _client(self.provider).notifications_silenced():
            log.debug("notification silenced: %s", title)
            return
        self.impl.notify(title, body, urgency=urgency)

    def set_badge(self, count: int | None) -> None:
        self.impl.set_badge(count)

    def open(self, target: str) -> None:
        self.impl.open(target)

    def pick_files(self, *, multiple: bool = False, filters: Sequence[str] = ()) -> list[Path]:
        return self.impl.pick_files(multiple=multiple, filters=filters)

    def pick_folder(self) -> Path | None:
        return self.impl.pick_folder()

    def reveal(self, path: Path) -> None:
        self.impl.reveal(path)

    def set_title(self, title: str) -> None:
        self.impl.set_title(title)


def _run_js(code: str) -> None:
    from nicegui import ui

    try:
        ui.run_javascript(code)
    except RuntimeError:  # no page here (a background task): nothing to show
        log.debug("no page to run %s", code[:40])


def _notify_in_page(title: str, body: str, urgency: Urgency) -> None:
    from nicegui import ui

    try:
        ui.notify(f"{title}: {body}" if body else title, type="warning" if urgency == "high" else "info")
    except RuntimeError:
        pass


def _ask_path_unavailable(kind: str) -> str | None:
    raise HostUnavailable(
        f"a browser cannot give file paths: pick {kind} in the TGZR desktop, or type the path in the app"
    )
