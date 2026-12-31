"""The Rust window: :class:`RustDisplay` turns the desktop's state
(:class:`tgzr.edge.desktop_common.desktop.Desktop`) into commands for the window's program,
and the program's events into calls of the desktop. All in one thread, :meth:`Loop.run`.

The program never gets the agent's address nor its secret: it shows what it is told.
"""

from __future__ import annotations

import queue
import re
import signal
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from tgzr.edge.desktop_common import startup
from tgzr.edge.desktop_common.cli import DesktopOptions
from tgzr.edge.desktop_common.closing import say, wait_exit
from tgzr.edge.desktop_common.desktop import MAIN, Desktop, OrgView
from tgzr.edge.desktop_common.one_desktop import run_one_desktop
from tgzr.edge.home_manager import org_slug

from .program import WINDOWS_HELP, CannotShow, Program, find_program, linux_help, missing_libraries, show_error

__all__ = ["Loop", "RustDisplay", "file_filter", "run_window"]

CLOSING = "closing"
DIALOG_WIDTH = 460


class Loop:
    """Runs callables one after the other in the thread of :meth:`run`; others only :meth:`post`."""

    def __init__(self) -> None:
        self._queue: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()
        self._ended = False
        self.code = 0

    def post(self, fn: Callable[[], None]) -> None:
        self._queue.put(fn)

    def background(self, fn: Callable[[], Any], callback: Callable[[Any, Exception | None], None]) -> None:
        def work() -> None:
            try:
                result, error = fn(), None
            except Exception as e:  # noqa: BLE001 - shown by the callback
                result, error = None, e
            self.post(lambda: callback(result, error))

        threading.Thread(target=work, daemon=True).start()

    def end(self, code: int = 0) -> None:
        self._ended, self.code = True, code

    def run(self, idle: Callable[[], None] | None = None) -> int:
        """``idle`` is called each time nothing more is waiting."""
        while not self._ended:
            if idle is not None and self._queue.empty():
                idle()
            try:
                # Not for ever: on Windows a Ctrl-C only reaches Python between two waits.
                fn = self._queue.get(timeout=1)
            except queue.Empty:
                continue
            fn()
        return self.code


def file_filter(text: str) -> dict[str, Any]:
    """``Images (*.png *.jpg)`` (how apps give it) for the program: its name and patterns."""
    found = re.search(r"\(([^()]*)\)\s*$", text)
    patterns = (found.group(1) if found else text).replace(";", " ").split()
    return {"name": text, "patterns": patterns or ["*"]}


def page_name(view: OrgView) -> str:
    """The page's name in the program (letters, digits, ``-`` and ``_`` only)."""
    return f"page-{view.window}-{re.sub(r'[^A-Za-z0-9-]', '_', org_slug(view.org))}"


class RustDisplay:
    """A :class:`tgzr.edge.desktop_common.desktop.Display`."""

    def __init__(self, loop: Loop, home: Path) -> None:
        self.loop = loop
        self.home = home
        self.desktop: Desktop | None = None  # set by run_window: each needs the other
        self.send: Callable[[dict[str, Any]], None] = lambda _c: None
        self.started = threading.Event()
        self._tray = False
        self._dirty = False
        self._sent: dict[tuple[str, ...], Any] = {}  # what the program was last told, to send only changes
        self._pages: dict[str, OrgView] = {}
        self._windows: set[str] = set()
        self._ready: set[str] = set()  # windows whose panel can draw
        self._asked: dict[str, tuple[dict[str, Any], Callable[[bool], None]]] = {}
        self._picking: dict[str, Callable[[Any], None]] = {}
        self._numbers = 0

    def _number(self) -> str:
        self._numbers += 1
        return str(self._numbers)

    # -- the desktop's state, drawn ----------------------------------------------------------

    def changed(self) -> None:
        self._dirty = True

    def draw(self) -> None:
        """Send what changed since the last drawing (called when nothing else is waiting)."""
        desktop = self.desktop
        if not self._dirty or desktop is None or MAIN not in self._windows:
            return
        self._dirty = False
        if desktop.closing is not None:
            self._draw_closing()
            return
        items = [{"id": i.id, "text": i.text, "checked": i.checked} for i in desktop.tray_items()]
        self._once(("tray",), {"do": "tray", "items": items})
        rail = not desktop.rail_hidden
        view = desktop.views.get((MAIN, desktop.current)) if desktop.current and not desktop.showing_manage else None
        self._layout(MAIN, view, rail)
        content: dict[str, Any] = {"kind": "main", "rail": rail, "orgs": [vars(i) for i in desktop.rail_items()]}
        if desktop.showing_manage:
            content["manage"] = desktop.manage.view()
        elif view is not None and not view.loaded:
            content["status"] = _status(view)
        self._content(MAIN, content)
        for view in desktop.views.values():
            if view.window != MAIN:
                self._layout(view.window, view, False)
                self._content(view.window, {"kind": "popout", "status": _status(view)})

    def _draw_closing(self) -> None:
        assert self.desktop is not None and self.desktop.closing is not None
        c = self.desktop.closing
        if CLOSING not in self._windows:
            self._dialog_window(CLOSING, "Closing TGZR", 220)
        self._content(
            CLOSING, {"kind": "closing", "title": c.title, "lines": c.lines, "button": c.button, "hint": c.hint}
        )

    def _once(self, key: tuple[str, ...], command: dict[str, Any]) -> None:
        if self._sent.get(key) != command:
            self._sent[key] = command
            self.send(command)

    def _layout(self, window: str, view: OrgView | None, rail: bool) -> None:
        page = page_name(view) if view is not None and view.loaded else None
        panel = "rail" if rail else "none"
        self._once(("layout", window), {"do": "layout", "window": window, "panel": panel, "page": page})

    def _content(self, window: str, view: dict[str, Any]) -> None:
        if window in self._ready:  # else: sent when its panel says it is ready
            self._once(("content", window), {"do": "draw", "window": window, "view": view})

    # -- Display ---------------------------------------------------------------------------------

    def _open(self, window: str, title: str, width: int, height: int, dialog: bool = False) -> None:
        self._windows.add(window)
        self.send(
            {"do": "window", "window": window, "title": title, "width": width, "height": height, "dialog": dialog}
        )
        self.send({"do": "show", "window": window})
        self._dirty = True

    def open_main(self, title: str) -> None:
        self._open(MAIN, title, 1400, 900)

    def open_window(self, window: str, title: str) -> None:
        self._open(window, title, 1200, 800)

    def _dialog_window(self, window: str, title: str, height: int) -> None:
        self._open(window, title, DIALOG_WIDTH, height, dialog=True)

    def close_window(self, window: str) -> None:
        self._windows.discard(window)
        self._ready.discard(window)
        for key in [k for k in self._sent if k[-1] == window]:
            del self._sent[key]
        self.send({"do": "close", "window": window})

    def load(self, view: OrgView, url: str) -> None:
        page = page_name(view)
        self._pages[page] = view
        # Beside the Qt window's profiles: the two engines cannot share a folder.
        profile = (self.home / "desktop" / "profiles_rust" / org_slug(view.org)).resolve()
        self.send(
            {
                "do": "page",
                "page": page,
                "window": view.window,
                "url": url,
                "origin": view.origin,
                "profile": str(profile),
            }
        )

    def forget(self, view: OrgView) -> None:
        page = page_name(view)
        if self._pages.pop(page, None) is not None:
            self.send({"do": "forget", "page": page})

    def set_title(self, window: str, title: str) -> None:
        self.send({"do": "title", "window": window, "title": title})

    def show(self, window: str) -> None:
        self.send({"do": "show", "window": window})

    def hide(self, window: str) -> None:
        self.send({"do": "hide", "window": window})

    def has_tray(self) -> bool:
        return self._tray

    def message(self, text: str, seconds: float) -> None:
        self.draw()  # over what the window shows now
        self.send({"do": "message", "window": MAIN, "text": text, "seconds": seconds})

    def notify(self, title: str, body: str) -> None:
        self.send({"do": "notify", "title": title, "body": body})

    def open_url(self, url: str) -> None:
        self.send({"do": "open_url", "url": url})

    def reveal(self, folder: Path) -> None:
        self.send({"do": "reveal", "folder": str(folder)})

    def tell(self, text: str) -> None:
        self._ask("TGZR", text, "", "", lambda _yes: None)

    def ask(self, title: str, text: str, detail: str, yes: str, answered: Callable[[bool], None]) -> None:
        self._ask(title, text, detail, yes, answered)

    def _ask(self, title: str, text: str, detail: str, yes: str, answered: Callable[[bool], None]) -> None:
        window = f"dialog-{self._number()}"
        self._asked[window] = ({"kind": "dialog", "text": text, "detail": detail, "yes": yes}, answered)
        lines = sum(1 + len(line) // 55 for line in f"{text}\n{detail}".splitlines())
        self._dialog_window(window, title, min(130 + 21 * lines, 560))

    def _answer(self, window: str, yes: bool) -> None:
        _view, answered = self._asked.pop(window, (None, None))
        if answered is not None:
            self.close_window(window)
            answered(yes)

    def pick(self, kind: str, title: str, filters: Sequence[str], picked: Callable[[Any], None]) -> None:
        number = self._number()

        def answer(paths: list[str]) -> None:
            picked((paths[0] if paths else None) if kind == "folder" else paths)

        self._picking[number] = answer
        self.send(
            {"do": "pick", "id": number, "kind": kind, "title": title, "filters": [file_filter(f) for f in filters]}
        )

    def quit(self) -> None:
        self.loop.end()

    # -- the program's events ---------------------------------------------------------------------

    def on_event(self, e: dict[str, Any]) -> None:
        """In the loop's thread."""
        desktop, kind = self.desktop, e.get("event")
        assert desktop is not None
        window = str(e.get("window") or "")
        if kind == "started":
            self._tray = bool(e.get("tray"))
            self.started.set()
        elif kind == "panel":
            self.on_panel(window, e.get("data") or {})
        elif kind == "state":
            if window == MAIN and desktop.closing is None:
                desktop.window_state(
                    visible=bool(e.get("visible")), minimized=bool(e.get("minimized")), active=bool(e.get("active"))
                )
        elif kind == "close":
            self._tray = bool(e.get("tray"))
            if window == CLOSING:  # its close button: TGZR is already quitting
                return
            if window in self._asked:
                self._answer(window, False)
            else:
                desktop.close_requested(window)
        elif kind == "outside":
            desktop.outside(str(e.get("url") or ""))
        elif kind == "tray":
            desktop.tray_action(str(e.get("item") or ""))
        elif kind == "tray_click":
            desktop.tray_click()
        elif kind == "picked":
            if picked := self._picking.pop(str(e.get("id")), None):
                picked([str(p) for p in e.get("paths") or []])
        elif kind == "failed":
            self._failed(str(e.get("command") or ""), str(e.get("page") or ""), str(e.get("error") or ""))
        elif kind == "ended":
            say(f"the window's program ended (code {e.get('code')})")
            self.loop.end(1)

    def _failed(self, command: str, page: str, error: str) -> None:
        assert self.desktop is not None
        say(f"the window could not do {command!r}: {error}")
        if command == "page" and page in self._pages:
            view = self._pages[page]
            self.desktop.load_failed(view.window, view.org, error)
        elif command == "download":
            self.message(f"The download failed: {error}", 10)

    def on_panel(self, window: str, data: dict[str, Any]) -> None:
        """What the user did in one of TGZR's own pages."""
        desktop, do = self.desktop, data.get("do")
        assert desktop is not None
        org = str(data.get("org") or "")
        if do == "ready":
            self._ready.add(window)
            self._sent.pop(("content", window), None)
            if window in self._asked:
                self._content(window, self._asked[window][0])
            self._dirty = True
        elif do == "answer":
            self._answer(window, bool(data.get("yes")))
        elif do == "restart":
            view = next((v for v in desktop.views.values() if v.window == window and v.org == org), None)
            if view is not None:
                desktop.restart(window, org)
        elif do == "close_now" and desktop.closing is not None:
            desktop.closing.force()
        elif window != MAIN:
            return
        elif do == "select":
            desktop.select(org)
        elif do == "pop_out":
            desktop.pop_out(org)
        elif do == "add_org":
            desktop.show_manage("connections")
        elif do == "manage":
            desktop.show_manage()
        elif do == "manage_action":
            desktop.manage.do(str(data.get("action")), dict(data.get("args") or {}))
        elif do == "toggle_rail":
            desktop.toggle_rail()
        elif do == "confirm_quit":
            desktop.confirm_quit()


def _status(view: OrgView) -> dict[str, Any]:
    return {"org": view.org, "text": view.status, "button": view.button}


def _follow_agent(client: Any, loop: Loop, on_event: Callable[[str, dict[str, Any]], None]) -> threading.Event:
    """``GET /clients/events`` in a thread, reconnecting; set the answer to stop."""
    stop = threading.Event()

    def work() -> None:
        while not stop.is_set():
            try:
                for name, payload in client.client_events():
                    if stop.is_set():
                        return
                    loop.post(lambda n=name, p=payload: on_event(n, p))
            except Exception:  # noqa: BLE001, S110 - the agent restarted: reconnect
                pass
            stop.wait(2)

    threading.Thread(target=work, name="tgzr-agent-events", daemon=True).start()
    return stop


def run_window(opts: DesktopOptions, client: Any, directory_error: str = "") -> int:
    """Open the window (one desktop per home: a second one hands over to it)."""

    def show() -> int:
        try:
            if missing := missing_libraries():
                raise CannotShow(linux_help(missing))
            return _show(opts, client, directory_error, find_program())
        except CannotShow as e:
            show_error(str(e))
            return 1

    return run_one_desktop(opts, client, show)


def _show(opts: DesktopOptions, client: Any, directory_error: str, path: Path) -> int:
    loop = Loop()
    display = RustDisplay(loop, opts.home)
    desktop = Desktop(opts, client, display, loop.background)
    display.desktop = desktop
    no_engine = threading.Event()
    stop_events = threading.Event()

    def on_event(event: dict[str, Any]) -> None:  # the program's reading thread
        if event.get("event") == "no_web_engine":
            no_engine.set()
        loop.post(lambda: begin() if event.get("event") == "started" else None)
        loop.post(lambda: display.on_event(event))

    def begin() -> None:
        nonlocal stop_events
        display.open_main(desktop.title_for())
        desktop.start(directory_error)
        stop_events = _follow_agent(client, loop, desktop.on_event)
        loop.post(startup.shown)  # e.g. the first-run splash closes now

    program = Program(path, on_event, downloads=opts.home / "desktop" / "downloads")
    display.send = program.send
    previous = signal.signal(signal.SIGINT, lambda *_: loop.post(desktop.interrupt))
    waiting = threading.Event()

    def idle() -> None:
        display.draw()
        if desktop.closing is not None and not waiting.is_set():  # quitting: until the agent has exited
            waiting.set()
            pid = desktop.agent_pid or 0
            loop.background(lambda: wait_exit(pid, stop_events), lambda *_: loop.end())

    try:
        code = loop.run(idle)
    finally:
        signal.signal(signal.SIGINT, previous)
        stop_events.set()
        program.close()
    if no_engine.is_set():
        raise CannotShow(WINDOWS_HELP)
    return code
