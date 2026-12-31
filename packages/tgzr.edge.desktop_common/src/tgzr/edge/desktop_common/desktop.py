"""What a TGZR desktop does, without a user interface (desktop.md "What members see"): which
orgs the rail shows, starting and signing in to them, links, the tray, closing, what org
clients ask of the desktop. A window package gives a :class:`Display`, which only shows.

One thread runs all of it: the window calls :class:`Desktop` from its own thread, and
``background(fn, callback)`` runs ``fn`` elsewhere, then ``callback(result, error)`` back in
that thread.
"""

from __future__ import annotations

import time
import urllib.parse
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from tgzr.edge.home_manager import Home, fetch_org_info

from .cli import (
    DesktopOptions,
    invitation_needed,
    not_reloading,
    orgs_to_open,
    rail_hidden,
    remember_org,
    remember_rail_hidden,
    with_path,
)
from .closing import Closing, agent_pid, say
from .deeplink import DeepLinkError, origin_of, parse_link
from .manage import Manage

__all__ = ["MAIN", "Background", "Desktop", "Display", "OrgView", "RailItem", "TrayItem"]

MAIN = "main"  # the main window's name; a pop-out's is "popout-<n>"
TRAY_CLICK_DELAY = 0.5  # seconds: deactivated this recently by a tray click, the window was in front
MARKS = {"running": "●", "starting": "…", "crashed": "!", "failed": "!"}

Background = Callable[[Callable[[], Any], Callable[[Any, Exception | None], None]], None]


@dataclass
class OrgView:
    """One org's client in one window: a status text (starting, stopped...) with maybe a
    button that starts it again, or, ``loaded``, its page."""

    window: str
    org: str
    status: str = ""
    button: str = ""  # its label; empty: no button
    loaded: bool = False
    origin: str = ""  # the only origin its page may load
    restarting: bool = False
    path: str = "/"  # what the last start opens
    attempt: int = 0  # the last start asked for: an older one's answer is ignored
    signing_in: bool = False  # waiting for the browser sign-in

    @property
    def name(self) -> tuple[str, str]:
        return (self.window, self.org)

    def set_status(self, text: str, button: str = "") -> None:
        self.status, self.button, self.loaded = text, button, False


@dataclass(frozen=True)
class RailItem:
    org: str
    name: str
    suffix: str  # the state's mark and the badge
    selected: bool


@dataclass(frozen=True)
class TrayItem:
    id: str  # what tray_action() takes; empty: a separator
    text: str = ""
    checked: bool | None = None  # None: not checkable


class Display(Protocol):
    """The window. It draws the desktop's state and reports what the user does."""

    def changed(self) -> None:
        """The desktop's state changed: draw it again (soon; many changes may give one drawing)."""

    def load(self, view: OrgView, url: str) -> None:
        """Show ``url`` in the view's page, which may only load ``view.origin``."""

    def forget(self, view: OrgView) -> None:
        """The view is gone: drop its page."""

    def open_window(self, window: str, title: str) -> None:
        """A new pop-out."""

    def close_window(self, window: str) -> None: ...

    def set_title(self, window: str, title: str) -> None: ...

    def show(self, window: str) -> None:
        """Show the window, not minimized, and bring it to the front."""

    def hide(self, window: str) -> None: ...

    def has_tray(self) -> bool:
        """A system tray to come back from: without one, closing the window quits TGZR."""
        ...

    def message(self, text: str, seconds: float) -> None:
        """A passing message in the main window."""

    def notify(self, title: str, body: str) -> None:
        """A system notification."""

    def open_url(self, url: str) -> None:
        """In the system's browser (http, https, mailto)."""

    def reveal(self, folder: Path) -> None:
        """Open the folder in the file manager."""

    def tell(self, text: str) -> None:
        """A dialog with only an OK button."""

    def ask(self, title: str, text: str, detail: str, yes: str, answered: Callable[[bool], None]) -> None:
        """A question in a window of TGZR's own, never in an org's page. ``text`` is plain text
        (it can come from an org). Cancel is the default; closing it answers False."""

    def pick(
        self,
        kind: str,
        title: str,
        filters: Sequence[str],
        picked: Callable[[Any], None],
    ) -> None:
        """``kind``: ``file``, ``files`` (a list of paths, empty: cancelled) or ``folder`` (a path or None)."""

    def quit(self) -> None:
        """End the window's program."""


@dataclass
class MainWindowState:
    """What the window last reported about the main window."""

    visible: bool = True
    minimized: bool = False
    active: bool = False
    deactivated_at: float = field(default=-1e9)  # time.monotonic()


class Desktop:
    def __init__(
        self,
        opts: DesktopOptions,
        client: Any,
        display: Display,
        background: Background,
        *,
        fetch_info: Callable[..., Any] = fetch_org_info,
        find_agent: Callable[[Any], int | None] = agent_pid,
    ) -> None:
        self.opts = opts
        self.client = client
        self.display = display
        self.background = background
        self.fetch_info = fetch_info
        self.find_agent = find_agent
        self.home = Home.create(opts.home)
        self.rail: list[str] = []
        self.rail_hidden = opts.single or rail_hidden(opts.home)
        self.views: dict[tuple[str, str], OrgView] = {}
        self.rows: dict[str, dict[str, Any]] = {}  # the agent's clients
        self.current: str | None = None
        self.showing_manage = False
        self.state = MainWindowState()
        self.closing: Closing | None = None  # while TGZR quits
        self.agent_pid: int | None = None  # what quitting waits for
        self._popouts = 0
        self._shown: set[str] = set()  # what the agent was last told
        self.manage = Manage(self)

    def start(self, directory_error: str = "") -> None:
        """Open the first org, or Manage. ``directory_error``: the org directory could not give
        this new home its default org: say so, over Manage's "Add an org" (the next start tries
        again)."""
        rail, first = orgs_to_open(self.opts, [o.url for o in self.home.orgs()])
        for org in rail:
            self.add_rail(org)
        if directory_error:
            self.show_manage("connections")
            self.display.tell(
                f"TGZR could not get its default org: {directory_error}.\n\n"
                "Add an org with its URL, or start TGZR again later to try again."
            )
        elif first:
            self.select(first, self.opts.link.client_path() if self.opts.link else "/")
        else:
            self.show_manage("connections")

    def changed(self) -> None:
        self._sync_shown()
        self.display.changed()

    def _sync_shown(self) -> None:
        """Tell the agent which orgs are on screen: it never stops their clients as idle."""
        shown = {v.org for v in self.views.values() if v.window != MAIN}
        if self.current and self.state.visible and not self.showing_manage and self.closing is None:
            shown.add(self.current)
        for org in shown ^ self._shown:
            on = org in shown
            self.background(lambda o=org, s=on: self.client.client_shown(o, s), lambda _r, _e: None)
        self._shown = shown

    # -- names and titles ------------------------------------------------------------

    def org_name(self, org: str) -> str:
        try:
            return self.home.org(org).name
        except Exception:  # noqa: BLE001 - not in the home, or a damaged home
            return org

    def display_name(self, org: str) -> str:
        """The org's name, or its host while the name is not known (stored as the URL)."""
        name = self.org_name(org)
        if name.rstrip("/") == org.rstrip("/"):
            return urllib.parse.urlsplit(org).netloc or org
        return name

    def title_for(self, text: str = "") -> str:
        """A window title: ``TGZR — <text>``, marked while the clients run a repository's code
        (``--dev-repo``: its folder's name) or in reload mode."""
        title = f"TGZR — {text}" if text else "TGZR"
        modes = []
        if self.opts.dev_repo:
            modes.append(f"dev repo {Path(self.opts.dev_repo).name}")
        if self.opts.reload:
            modes.append("reload mode")
        return f"{title} ({', '.join(modes)})" if modes else title

    # -- rail --------------------------------------------------------------------------

    def add_rail(self, org: str) -> None:
        if org in self.rail:
            return
        if not self.home.has_org(org):
            self.home.add_org(org)
        self.rail.append(org)
        self.learn_name(org)
        self.changed()

    def learn_name(self, org: str) -> None:
        """Ask the org its name (its public ``/info``) and keep it in the home: the rail,
        the tray menu, Manage and pop-out titles show it. An unreachable org keeps its label."""

        def done(info: Any, error: Exception | None) -> None:
            if error is None and info is not None and info.name and info.name != self.org_name(org):
                self.home.add_org(org, info.name)
                self.changed()

        self.background(lambda: self.fetch_info(org, timeout=3), done)

    def remove_rail(self, org: str) -> None:
        if org in self.rail:
            self.rail.remove(org)
        for view in [v for v in self.views.values() if v.org == org]:
            self._drop(view)
            if view.window != MAIN:
                self.display.close_window(view.window)
        if self.current == org:
            self.current = None
            self.showing_manage = True
        self.changed()

    def _drop(self, view: OrgView) -> None:
        view.attempt += 1  # a start or a sign-in still waiting must not touch it
        self.views.pop(view.name, None)
        self.display.forget(view)

    def rail_items(self) -> list[RailItem]:
        items = []
        for org in self.rail:
            row = self.rows.get(org, {})
            mark, badge = MARKS.get(str(row.get("state")), ""), row.get("badge")
            suffix = " ".join(str(p) for p in (mark, badge) if p)
            selected = org == self.current and not self.showing_manage
            items.append(RailItem(org, self.display_name(org), suffix, selected))
        return items

    def toggle_rail(self) -> None:
        """Show or hide the org rail (remembered for the next start)."""
        if self.opts.single:  # one org, never a rail
            return
        self.rail_hidden = not self.rail_hidden
        remember_rail_hidden(self.opts.home, self.rail_hidden)
        self.changed()

    # -- org views -----------------------------------------------------------------------

    def view(self, org: str, window: str = MAIN) -> OrgView:
        if (window, org) not in self.views:
            self.views[(window, org)] = OrgView(window, org)
        return self.views[(window, org)]

    def select(self, org: str, path: str = "/") -> None:
        self.add_rail(org)
        self.current, self.showing_manage = org, False
        view = self.view(org)
        remember_org(self.opts.home, org)
        if view.loaded and self.rows.get(org, {}).get("state") == "running":
            if path != "/":
                self.display.load(view, view.origin + path)
        elif view.signing_in:  # the browser is open already: do not open it again
            view.path = path if path != "/" else view.path
        else:
            self.start_in(view, path)
        self.changed()

    def restart(self, window: str, org: str) -> None:
        """The view's button: start its org again at the same place."""
        if view := self.views.get((window, org)):
            self.start_in(view, view.path)

    def start_in(self, view: OrgView, path: str = "/", signed_in: bool = False) -> None:
        """Start ``view``'s org and load it at ``path``. An org never opened on this computer
        needs a sign-in first: the browser opens, then the start goes on (``signed_in``: that
        was just done, never ask twice in a row)."""
        org = view.org
        view.path = path
        view.signing_in = False
        view.set_status(f"Starting {self.org_name(org)}…")
        view.attempt += 1
        attempt = view.attempt

        def done(row: Any, error: Exception | None) -> None:
            if attempt != view.attempt:
                return
            if error is not None:
                code = getattr(error, "code", "")
                if code == "not_signed_in" and not signed_in:
                    self.sign_in_then_start(view)
                elif code == "membership_required":
                    view.set_status(invitation_needed(self.org_name(org), error), "Try again")
                else:
                    view.set_status(f"{self.org_name(org)} could not start:\n{error}", "Restart")
                self.changed()
                return
            self._load(view, row["launch_url"], path)
            if row.get("message"):
                self.display.message(f"{self.org_name(org)}: {row['message']}", 15)
            if warning := not_reloading(self.opts, self.org_name(org), row):
                self.display.message(warning, 30)

        self.background(lambda: self.client.start_client(org, **self.opts.start_options()), done)
        self.changed()

    def _load(self, view: OrgView, launch_url: str, path: str = "/") -> None:
        view.origin = origin_of(launch_url)
        view.loaded = True
        self.display.load(view, with_path(launch_url, path))
        self.changed()

    def load_failed(self, window: str, org: str, error: str) -> None:
        """The window could not make the view's page."""
        if view := self.views.get((window, org)):
            view.set_status(f"{self.org_name(org)} could not be shown:\n{error}", "Restart")
            self.changed()

    def sign_in_then_start(self, view: OrgView) -> None:
        """Sign in through the browser, then start. The button starts again, which opens the
        browser again: the agent cancels the older sign-in."""
        org = view.org
        view.signing_in = True
        view.set_status(f"Sign in to {self.org_name(org)} in your browser to open it here.", "Open the browser again")
        attempt = view.attempt

        def done(_result: Any, error: Exception | None) -> None:
            if attempt != view.attempt:
                return  # a newer start took over, or the org was removed
            view.signing_in = False
            if error is not None:
                view.set_status(f"Not signed in to {self.org_name(org)}:\n{error}", "Sign in")
                self.changed()
                return
            self.start_in(view, view.path, signed_in=True)

        self.background(lambda: self.client.sign_in(org), done)

    def pop_out(self, org: str, path: str = "/") -> None:
        """The org in its own window (the rail's Pop out, a ``?window=new`` link), at ``path``."""
        self.add_rail(org)
        self._popouts += 1
        window = f"popout-{self._popouts}"
        self.display.open_window(window, self.title_for(self.org_name(org)))
        self.start_in(self.view(org, window), path)

    # -- the main window and the tray ------------------------------------------------------

    def window_state(self, *, visible: bool, minimized: bool, active: bool) -> None:
        """What the main window has become (its own changes and the system's)."""
        if self.state.active and not active:
            self.state.deactivated_at = time.monotonic()
        self.state.visible, self.state.minimized, self.state.active = visible, minimized, active
        self.changed()

    def on_screen(self) -> bool:
        return self.state.visible and not self.state.minimized

    def in_front(self) -> bool:
        """The window is the active one. A click on the tray icon may take the activation from
        it first (Windows' taskbar does): just before the click counts as in front too."""
        return self.state.active or time.monotonic() - self.state.deactivated_at < TRAY_CLICK_DELAY

    def show_and_raise(self) -> None:
        self.state.visible, self.state.minimized = True, False
        self.display.show(MAIN)
        self.changed()

    def hide_to_tray(self) -> None:
        """Hide the window (TGZR keeps running in the tray); the agent sees the view hidden."""
        self.state.visible = self.state.active = False
        self.display.hide(MAIN)
        self.changed()

    def tray_click(self) -> None:
        """Hide the window when it is in front; otherwise (hidden, minimized, or behind other
        windows) show it and bring it to the front."""
        if self.on_screen() and self.in_front():
            self.hide_to_tray()
        else:
            self.show_and_raise()

    def tray_items(self) -> list[TrayItem]:
        """The tray menu: show/hide, one item per org, Manage, the rail and Quit."""
        items = [TrayItem("toggle", "Hide TGZR" if self.on_screen() else "Show TGZR"), TrayItem("")]
        items += [TrayItem(f"org:{i.org}", i.name, i.selected) for i in self.rail_items()]
        items += [TrayItem("manage", "Manage…"), TrayItem("")]
        if not self.opts.single:
            items.append(TrayItem("rail", "Show the org rail" if self.rail_hidden else "Hide the org rail"))
        return [*items, TrayItem("quit", "Quit")]

    def tray_action(self, item: str) -> None:
        if item == "toggle":
            if self.on_screen():
                self.hide_to_tray()
            else:
                self.show_and_raise()
        elif item == "manage":
            self.show_and_raise()
            self.show_manage()
        elif item == "rail":
            self.toggle_rail()
        elif item == "quit":
            self.quit()
        elif item.startswith("org:"):
            self.show_and_raise()
            self.select(item[4:])

    def show_manage(self, tab: str | None = None) -> None:
        self.showing_manage = True
        if tab is not None:
            self.manage.tab = tab
        self.manage.refresh()
        self.changed()

    def close_requested(self, window: str) -> None:
        """A window's close button. The main one hides to the tray, where only Quit ends TGZR;
        without a tray it closes the desktop and leaves the agent running."""
        if window != MAIN:
            for view in [v for v in self.views.values() if v.window == window]:
                self._drop(view)
            self.display.close_window(window)
            self.changed()
            return
        if self.display.has_tray():
            self.hide_to_tray()
            return
        for org in self.rail:
            try:
                self.client.client_shown(org, False)
            except Exception:  # noqa: BLE001, S110 - the agent keeps the budget anyway
                pass
        self.display.quit()

    # -- quitting -------------------------------------------------------------------------

    def confirm_quit(self) -> None:
        """The rail's Quit: a button is easier to hit by accident than the tray's menu item."""
        self.display.ask(
            "Quit TGZR", "Quit TGZR? This closes every org.", "", "Quit", lambda yes: self.quit() if yes else None
        )

    def quit(self, force: bool = False) -> None:
        """The tray's Quit: close TGZR for good and stop the agent with its org clients
        (the close button only hides the window). The windows close at once; the process
        ends once the agent has exited, the "Closing TGZR" window showing what it waits for.
        ``force`` (a Ctrl-C): kill the org clients instead of stopping them cleanly."""
        if self.closing is not None:  # already quitting: Close now
            self.closing.force()
            return
        for view in list(self.views.values()):
            self._drop(view)
            if view.window != MAIN:
                self.display.close_window(view.window)
        self.display.hide(MAIN)
        self.agent_pid = self.find_agent(self.opts.home)
        try:
            self.client.shutdown(force=force)
        except Exception as e:  # noqa: BLE001 - not started by `tgzr agent`, or gone: nothing to wait for
            say(f"the agent did not stop: {e}")
            self.agent_pid = None
        if self.agent_pid is None:
            self.display.quit()
            return
        self.closing = Closing(self.client, self.display.changed, self.display.quit, forced=force)
        self.display.changed()

    def interrupt(self) -> None:
        """A Ctrl-C in the terminal: quit, killing the org clients; a second one quits
        without waiting for the agent."""
        say("Ctrl-C")
        self.quit(force=True)

    # -- links and the agent's events --------------------------------------------------------

    def known_orgs(self) -> list[str]:
        """The org URLs a link's host can match: the rail (only one with ``--single``), the
        home's orgs and the agent's clients, so an ``http://`` development org keeps its scheme."""
        known = list(self.rail)
        try:
            known += [o.url for o in self.home.orgs()]
        except Exception:  # noqa: BLE001, S110 - a damaged home: the rail and the agent still answer
            pass
        return [*known, *self.rows]

    def outside(self, url: str) -> None:
        """A page asked for an address its view may not load: a ``tgzr://`` link comes here,
        the web goes to the browser, anything else is ignored."""
        if url.lower().startswith("tgzr:"):
            self.open_link(url)
        elif url.lower().startswith(("http:", "https:", "mailto:")):
            self.display.open_url(url)

    def open_link(self, link: str) -> None:
        """Show the window at ``link``; an empty link only shows it (a second ``tgzr``).
        A ``?window=new`` link opens the org in its own window instead."""
        if not link:
            self.show_and_raise()
            return
        try:
            parsed = parse_link(link)
        except DeepLinkError as e:
            self.display.message(str(e), 10)
            return
        org = parsed.org_url(self.known_orgs())
        if parsed.new_window:
            self.pop_out(org, parsed.client_path())
            return
        self.show_and_raise()
        self.select(org, parsed.client_path())

    def on_event(self, name: str, payload: dict[str, Any]) -> None:
        """One of the agent's ``GET /clients/events``."""
        if self.closing is not None:
            self.closing.on_event(name, payload)
        elif name == "clients":
            self.on_clients(payload.get("clients") or [])
        elif name == "open":
            self.open_link(str(payload.get("link") or ""))
        elif name == "host":
            self.on_host(payload)

    def on_clients(self, rows: list[dict[str, Any]]) -> None:
        self.rows = {r["org"]: r for r in rows}
        for view in list(self.views.values()):
            row = self.rows.get(view.org)
            if row is None:
                continue
            state, origin = row.get("state"), str(row.get("origin") or "")
            if state in ("stopped", "starting") and row.get("message") == "restarting":
                view.set_status(f"Restarting {self.org_name(view.org)}…")
                view.restarting = True
            elif view.loaded and state in ("crashed", "stopped", "failed"):
                text = "stopped" + (f": {row['message']}" if row.get("message") else "")
                view.set_status(f"{self.org_name(view.org)} {text}", "Restart")
            elif state == "running" and origin and view.restarting:
                # restarted from the client (Packages, Updates): load the new one
                view.restarting = False
                self._load_running(view)
        self.manage.on_clients(rows)

    def _load_running(self, view: OrgView) -> None:
        attempt = view.attempt

        def done(url: Any, error: Exception | None) -> None:
            if error is None and attempt == view.attempt:
                self._load(view, url)

        self.background(lambda: self.client.client_link(view.org), done)

    def on_host(self, req: dict[str, Any]) -> None:
        """What an org's client asks of the desktop (its Host service)."""
        op, args, rid = req.get("op"), req.get("args") or {}, str(req.get("id"))
        name = self.org_name(str(req.get("org")))

        def reply(result: Any) -> None:
            self.background(lambda: self.client.host_reply(rid, result), lambda _r, _e: None)

        if op == "notify":
            self.display.notify(str(args.get("title") or name), str(args.get("body") or ""))
        elif op == "open":
            target = str(args.get("target") or "")
            if target.startswith("tgzr:"):
                self.open_link(target)
            elif target.startswith(("http:", "https:")):
                self.display.open_url(target)
        elif op == "reveal":
            path = Path(str(args.get("path") or ""))
            self.display.reveal(path if path.is_dir() else path.parent)
        elif op == "set_title":
            self.display.set_title(MAIN, self.title_for(str(args.get("title") or "")))
        elif op == "pick_files":
            filters = [str(f) for f in args.get("filters") or []]
            many = bool(args.get("multiple"))
            title = f"{name}: choose files" if many else f"{name}: choose a file"
            self.display.pick("files" if many else "file", title, filters, reply)
        elif op == "pick_folder":
            self.display.pick("folder", f"{name}: choose a folder", [], reply)
        elif op == "approve_indexes":
            self.approve_indexes(name, [str(i.get("url")) for i in args.get("indexes") or []], reply)

    def approve_indexes(self, org_name: str, urls: list[str], answered: Callable[[bool], None]) -> None:
        """Ask the user to approve the package indexes an org's update waits for (V3-D26, a
        computer without a managing org). Here and not in the org's page: the page runs the
        org's packages, which must not approve an index by themselves. The agent, which chose
        ``urls``, approves them once the answer is yes."""
        self.show_and_raise()
        self.display.ask(
            "TGZR",
            f"The update of {org_name} installs packages from:\n\n" + "\n".join(urls),
            "Packages run on this computer as you do. Approve only if you trust who publishes there. "
            "You can remove an approval in Manage > Publishers.",
            "Approve",
            answered,
        )
