"""The TGZR window (desktop.md "What members see"): the org rail, one Qt
WebEngine view per org (one profile per org, V3-D21), pop-out windows and the
Manage view. Everything that talks to the agent runs off the GUI thread.
"""

from __future__ import annotations

import sys
import threading
import time
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from filelock import FileLock, Timeout
from PySide6.QtCore import QObject, QStandardPaths, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QFontMetrics, QIcon, QKeySequence, QMouseEvent, QShortcut
from PySide6.QtWebEngineCore import (
    QWebEngineDownloadRequest,
    QWebEngineFullScreenRequest,
    QWebEnginePage,
    QWebEnginePermission,
    QWebEngineProfile,
    QWebEngineSettings,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QSystemTrayIcon,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from tgzr.edge.home_manager import Home, fetch_org_info, org_slug

from . import startup
from .cli import (
    DesktopOptions,
    allow_foreground,
    invitation_needed,
    not_reloading,
    orgs_to_open,
    rail_hidden,
    remember_org,
    remember_rail_hidden,
    with_path,
)
from .closing import ClosingWindow, agent_pid, say, watch_interrupts
from .deeplink import DeepLinkError, allowed_navigation, clipboard_allowed, origin_of, parse_link

__all__ = ["MainWindow", "OrgPage", "app_icon", "hand_over", "run_window"]

ICON_PATH = Path(__file__).parent / "icons" / "tgzr.png"
TRAY_CLICK_DELAY = 0.5  # seconds: deactivated this recently by a tray click, the window was in front


def app_icon() -> QIcon:
    """The TGZR icon: the window's, the taskbar's and the tray's."""
    return QIcon(str(ICON_PATH))


def tray_available() -> bool:
    """A system tray to come back from: without one, closing the window quits TGZR."""
    return QSystemTrayIcon.isSystemTrayAvailable()


class Invoker(QObject):
    """Runs a callable in a thread and its callback in the GUI thread."""

    done = Signal(object, object, object)  # callback, result, error

    def __init__(self) -> None:
        super().__init__()
        self.done.connect(lambda cb, result, error: cb(result, error))

    def run(self, fn: Callable[[], Any], callback: Callable[[Any, Exception | None], None]) -> None:
        def work() -> None:
            try:
                result, error = fn(), None
            except Exception as e:  # noqa: BLE001 - shown by the callback
                result, error = None, e
            self.done.emit(callback, result, error)

        threading.Thread(target=work, daemon=True).start()


class AgentEvents(QThread):
    """``GET /clients/events``, reconnecting; emits ``(event, payload)``."""

    received = Signal(str, dict)

    def __init__(self, client: Any) -> None:
        super().__init__()
        self.client = client
        self._stop = threading.Event()

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                for name, payload in self.client.client_events():
                    if self._stop.is_set():
                        return
                    self.received.emit(name, payload)
            except Exception:  # noqa: BLE001, S110 - the agent restarted: reconnect
                pass
            self._stop.wait(2)

    def stop(self) -> None:
        self._stop.set()


class OrgPage(QWebEnginePage):
    """Navigation control: other origins open in the system browser; tgzr:// links go to the desktop."""

    def __init__(
        self, profile: QWebEngineProfile, open_link: Callable[[str], None], parent: QObject | None = None
    ) -> None:
        super().__init__(profile, parent)
        self.client_origin = ""
        self.open_link = open_link
        self.permissionRequested.connect(self.permission_requested)

    def permission_requested(self, permission: QWebEnginePermission) -> None:
        """The clipboard for the page's own client (its Copy buttons); other permissions stay
        unanswered, which refuses them."""
        if permission.permissionType() == QWebEnginePermission.PermissionType.ClipboardReadWrite:
            if clipboard_allowed(self.client_origin, permission.origin().toString()):
                permission.grant()
            else:
                permission.deny()

    def acceptNavigationRequest(self, url: QUrl | str, type: QWebEnginePage.NavigationType, isMainFrame: bool) -> bool:  # noqa: N802, A002
        text = url.toString() if isinstance(url, QUrl) else str(url)
        if allowed_navigation(self.client_origin, text):
            return True
        if text.lower().startswith("tgzr:"):
            self.open_link(text)
        elif text.lower().startswith(("http:", "https:", "mailto:")):
            QDesktopServices.openUrl(QUrl(text))
        return False

    def createWindow(self, type: QWebEnginePage.WebWindowType) -> QWebEnginePage:  # noqa: N802, A002
        # target=_blank: a throwaway page whose first navigation goes to the system browser.
        page = OrgPage(self.profile(), self.open_link, self)
        page.client_origin = ""
        return page


class OrgView(QWidget):
    """One org's client: a status panel (starting, stopped + Restart) or the web view.

    A page asking for fullscreen (``requestFullscreen``, NiceGUI's ``ui.fullscreen``)
    gets it: ``fullscreen(on)`` is called (by default the view's window goes
    fullscreen and back) and Escape leaves it."""

    def __init__(
        self,
        org: str,
        profile: QWebEngineProfile,
        open_link: Callable[[str], None],
        restart: Callable[[], None],
        fullscreen: Callable[[bool], None] | None = None,
    ) -> None:
        super().__init__()
        self.org = org
        self.fullscreen = fullscreen or self.window_fullscreen
        self._window_state: Qt.WindowState | None = None
        self.stack = QStackedWidget()
        status = QWidget()
        lay = QVBoxLayout(status)
        lay.addStretch()
        self.status = QLabel()
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status.setWordWrap(True)
        self.restart = QPushButton("Restart")
        # clicked passes a 'checked' bool: never let it reach the callback's arguments.
        self.restart.clicked.connect(lambda _checked=False: restart())
        lay.addWidget(self.status)
        lay.addWidget(self.restart, alignment=Qt.AlignmentFlag.AlignCenter)
        lay.addStretch()
        self.view = QWebEngineView()
        self.page = OrgPage(profile, open_link, self.view)
        self.view.setPage(self.page)
        self.view.settings().setAttribute(QWebEngineSettings.WebAttribute.FullScreenSupportEnabled, True)
        self.page.fullScreenRequested.connect(self.fullscreen_requested)
        # Escape leaves the page's fullscreen; enabled only then (pages use Escape too).
        self.exit_fullscreen = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self.exit_fullscreen.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.exit_fullscreen.activated.connect(lambda: self.page.triggerAction(QWebEnginePage.WebAction.ExitFullScreen))
        self.exit_fullscreen.setEnabled(False)
        self.stack.addWidget(status)
        self.stack.addWidget(self.view)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.stack)
        self.loaded = False
        self.restarting = False
        self.path = "/"  # what the last start opens
        self.attempt = 0  # the last start asked for: an older one's answer is ignored
        self.signing_in = False  # waiting for the browser sign-in

    def set_status(self, text: str, restart: bool = False, button: str = "Restart") -> None:
        """``restart``: also show the button that starts the org again, labelled ``button``."""
        self.status.setText(text)
        self.restart.setText(button)
        self.restart.setVisible(restart)
        self.stack.setCurrentIndex(0)
        self.loaded = False

    def load(self, launch_url: str, path: str = "/") -> None:
        self.page.client_origin = origin_of(launch_url)
        self.view.load(QUrl(with_path(launch_url, path)))
        self.stack.setCurrentIndex(1)
        self.loaded = True

    def go(self, path: str) -> None:
        self.view.load(QUrl(self.page.client_origin + path))

    def fullscreen_requested(self, request: QWebEngineFullScreenRequest) -> None:
        request.accept()
        on = request.toggleOn()
        self.exit_fullscreen.setEnabled(on)
        self.fullscreen(on)

    def window_fullscreen(self, on: bool) -> None:
        """The view's window fullscreen, then back to its previous state (maximized...)."""
        win = self.window()
        if on:
            if self._window_state is None:
                self._window_state = win.windowState()
            win.showFullScreen()
        elif self._window_state is not None:
            state, self._window_state = self._window_state, None
            win.setWindowState(state)
            win.show()


RAIL_WIDTH = 120  # the rail's buttons show each org's full name (elided when too long)


class RailButton(QToolButton):
    popout = Signal(str)

    def __init__(self, org: str, name: str) -> None:
        super().__init__()
        self.org = org
        self.name = name
        self.badge: int | None = None
        self.state = "stopped"
        self.setCheckable(True)
        self.setFixedSize(RAIL_WIDTH, 36)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.set_name(name)

    def set_name(self, name: str) -> None:
        self.name = name
        self.setToolTip(f"{name}\n{self.org}\n(middle-click: pop out)")
        self.set_badge(self.badge, self.state)

    def set_badge(self, badge: int | None, state: str) -> None:
        self.badge, self.state = badge, state
        mark = {"running": "●", "starting": "…", "crashed": "!", "failed": "!"}.get(state, "")
        suffix = (f" {mark}" if mark else "") + (f" {badge}" if badge else "")
        metrics = QFontMetrics(self.font())
        room = self.width() - 16 - metrics.horizontalAdvance(suffix)
        self.setText(metrics.elidedText(self.name, Qt.TextElideMode.ElideRight, room) + suffix)

    def mousePressEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        if e.button() == Qt.MouseButton.MiddleButton:
            self.popout.emit(self.org)
            return
        super().mousePressEvent(e)

    def _menu(self, pos: Any) -> None:
        menu = QMenu(self)
        act = QAction("Pop out", menu)
        act.triggered.connect(lambda: self.popout.emit(self.org))
        menu.addAction(act)
        menu.exec(self.mapToGlobal(pos))


class MainWindow(QMainWindow):
    def __init__(self, opts: DesktopOptions, client: Any) -> None:
        super().__init__()
        self.opts = opts
        self.client = client
        self.invoker = Invoker()
        self.home = Home.create(opts.home)
        self.profiles: dict[str, QWebEngineProfile] = {}
        self.views: dict[str, OrgView] = {}
        self.buttons: dict[str, RailButton] = {}
        self.popouts: list[QMainWindow] = []
        self.rows: dict[str, dict[str, Any]] = {}
        self.current: str | None = None
        self._quitting = False
        self.closing: ClosingWindow | None = None  # shown while TGZR quits
        self._deactivated_at = 0.0  # when the window last stopped being the active one
        self._before_fullscreen: tuple[Qt.WindowState, bool] | None = None  # window state, rail visible
        self.setWindowTitle(self.title_for())
        self.resize(1400, 900)

        central = QWidget()
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.rail = QWidget()
        self.rail_layout = QVBoxLayout(self.rail)
        self.rail_layout.setContentsMargins(4, 4, 4, 4)
        self.rail_layout.addStretch()
        add = QToolButton()
        add.setText("+")
        add.setFixedSize(RAIL_WIDTH, 32)
        add.setToolTip("Add an org")
        add.clicked.connect(lambda: self.show_manage(tab=0))
        gear = QToolButton()
        gear.setText("⚙")
        gear.setFixedSize(RAIL_WIDTH, 32)
        gear.setToolTip("Manage")
        gear.clicked.connect(lambda: self.show_manage())
        self.rail_layout.addWidget(add)
        self.rail_layout.addWidget(gear)
        self.rail_hide = QToolButton()
        self.rail_hide.setText("Hide")
        self.rail_hide.setFixedSize(RAIL_WIDTH, 32)
        self.rail_hide.setToolTip("Hide the org rail (the tray menu shows it again)")
        self.rail_hide.clicked.connect(self.toggle_rail)
        self.rail_quit = QToolButton()
        self.rail_quit.setText("Quit")
        self.rail_quit.setFixedSize(RAIL_WIDTH, 32)
        self.rail_quit.setToolTip("Quit TGZR: closes every org (like the tray's Quit)")
        self.rail_quit.clicked.connect(self.confirm_quit)
        self.rail_layout.addWidget(self.rail_hide)
        self.rail_layout.addWidget(self.rail_quit)
        self.stack = QStackedWidget()
        from .manage import ManageView

        self.manage = ManageView(self)
        self.stack.addWidget(self.manage)
        outer.addWidget(self.rail)
        outer.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.rail.setVisible(not opts.single and not rail_hidden(opts.home))

        self.setWindowIcon(app_icon())
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip("TGZR")
        self.tray_menu = QMenu(self)
        self.tray_menu.aboutToShow.connect(self.update_toggle_action)
        self.update_toggle_action()
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self.on_tray_activated)
        self.tray.show()

        self.events = AgentEvents(client)
        self.events.received.connect(self.on_event)
        self.events.start()

        rail, first = orgs_to_open(opts, [o.url for o in self.home.orgs()])
        for org in rail:
            self.add_rail(org)
        if first:
            self.select(first, opts.link.client_path() if opts.link else "/")
        else:
            self.show_manage(tab=0)

    def directory_failed(self, error: str) -> None:
        """The org directory could not give this new home its default org: say so, over
        Manage's "Add an org" (the next start tries again)."""
        self.show_manage(tab=0)
        QMessageBox.warning(
            self,
            "TGZR",
            f"TGZR could not get its default org: {error}.\n\n"
            "Add an org with its URL, or start TGZR again later to try again.",
        )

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

    # -- rail -----------------------------------------------------------------------

    def org_name(self, org: str) -> str:
        try:
            return self.home.org(org).name
        except Exception:  # noqa: BLE001
            return org

    def display_name(self, org: str) -> str:
        """The org's name, or its host while the name is not known (stored as the URL)."""
        name = self.org_name(org)
        if name.rstrip("/") == org.rstrip("/"):
            return urllib.parse.urlsplit(org).netloc or org
        return name

    def add_rail(self, org: str) -> None:
        if org in self.buttons:
            return
        if not self.home.has_org(org):
            self.home.add_org(org)
        button = RailButton(org, self.display_name(org))
        button.clicked.connect(lambda _=False, o=org: self.select(o))
        button.popout.connect(self.pop_out)
        self.rail_layout.insertWidget(len(self.buttons), button)
        self.buttons[org] = button
        self.learn_name(org)

    def learn_name(self, org: str) -> None:
        """Ask the org its name (its public ``/info``) and keep it in the home: the rail,
        the tray menu, Manage and pop-out titles show it. An unreachable org keeps its label."""

        def done(info: Any, error: Exception | None) -> None:
            if error is not None or info is None or not info.name:
                return
            if info.name != self.org_name(org):
                self.home.add_org(org, info.name)
            if org in self.buttons:
                self.buttons[org].set_name(self.display_name(org))

        self.invoker.run(lambda: fetch_org_info(org, timeout=3), done)

    def remove_rail(self, org: str) -> None:
        button = self.buttons.pop(org, None)
        if button is not None:
            button.deleteLater()
        view = self.views.pop(org, None)
        if view is not None:
            view.attempt += 1  # a start or a sign-in still waiting must not touch it
            self.stack.removeWidget(view)
            view.deleteLater()

    def profile(self, org: str) -> QWebEngineProfile:
        if org not in self.profiles:
            profile = QWebEngineProfile(org_slug(org), self)  # one profile per org: isolated cookies and storage
            # Resolved: Chromium refuses a cache path with ".." in it (--home ../dev-home) and
            # then runs without its HTTP and GPU caches ("Unable to create cache").
            folder = (self.opts.home / "desktop" / "profiles" / org_slug(org)).resolve()
            profile.setPersistentStoragePath(str(folder))
            # Permissions (the clipboard, OrgPage.permission_requested) last the session: each
            # client start has a new local origin, remembered grants would only pile up.
            profile.setPersistentPermissionsPolicy(QWebEngineProfile.PersistentPermissionsPolicy.StoreInMemory)
            profile.setCachePath(str(folder / "cache"))
            profile.downloadRequested.connect(self.download_requested)
            self.profiles[org] = profile
        return self.profiles[org]

    def download_requested(self, download: QWebEngineDownloadRequest) -> None:
        """A page downloads a file (NiceGUI's ui.download): Save As, then Chromium writes it.
        The one place downloads are handled: a download manager would take over here."""
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation) or str(Path.home())
        name = download.downloadFileName() or "download"
        target = QFileDialog.getSaveFileName(self, "Save the file", str(Path(folder) / name))[0]
        if not target:
            download.cancel()
            return
        path = Path(target)
        download.setDownloadDirectory(str(path.parent))
        download.setDownloadFileName(path.name)
        download.accept()

    def view(self, org: str) -> OrgView:
        if org not in self.views:
            view = OrgView(
                org,
                self.profile(org),
                self.open_link,
                lambda o=org: self.start(o, path=self.views[o].path, force=True),
                fullscreen=self.page_fullscreen,
            )
            self.views[org] = view
            self.stack.addWidget(view)
        return self.views[org]

    def select(self, org: str, path: str = "/") -> None:
        self.add_rail(org)
        previous, self.current = self.current, org
        for o, b in self.buttons.items():
            b.setChecked(o == org)
        view = self.view(org)
        self.stack.setCurrentWidget(view)
        remember_org(self.opts.home, org)
        if previous and previous != org:
            self.invoker.run(lambda: self.client.client_shown(previous, False), lambda _r, _e: None)
        self.invoker.run(lambda: self.client.client_shown(org, True), lambda _r, _e: None)
        if view.loaded and self.rows.get(org, {}).get("state") == "running":
            if path != "/":
                view.go(path)
            return
        if view.signing_in:  # the browser is open already: do not open it again
            view.path = path if path != "/" else view.path
            return
        self.start(org, path=path)

    def page_fullscreen(self, on: bool) -> None:
        """An org's page went fullscreen (a slide show): the window too, without the
        rail; back to the previous window state and rail when it leaves."""
        if on:
            if self._before_fullscreen is None:
                self._before_fullscreen = (self.windowState(), self.rail.isVisible())
            self.rail.hide()
            self.showFullScreen()
        elif self._before_fullscreen is not None:
            (state, rail), self._before_fullscreen = self._before_fullscreen, None
            self.rail.setVisible(rail)
            self.setWindowState(state)
            self.show()

    def start(self, org: str, path: str = "/", force: bool = False) -> None:
        view = self.view(org)
        self.start_in(view, path)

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
                    view.set_status(invitation_needed(self.org_name(org), error), restart=True, button="Try again")
                else:
                    view.set_status(f"{self.org_name(org)} could not start:\n{error}", restart=True)
                return
            view.load(row["launch_url"], path)
            if row.get("message"):
                self.statusBar().showMessage(f"{self.org_name(org)}: {row['message']}", 15000)
            if warning := not_reloading(self.opts, self.org_name(org), row):
                self.statusBar().showMessage(warning, 30000)

        self.invoker.run(lambda: self.client.start_client(org, **self.opts.start_options()), done)

    def sign_in_then_start(self, view: OrgView) -> None:
        """Sign in through the browser, then start. The button starts again, which opens the
        browser again: the agent cancels the older sign-in."""
        org = view.org
        view.signing_in = True
        view.set_status(
            f"Sign in to {self.org_name(org)} in your browser to open it here.",
            restart=True,
            button="Open the browser again",
        )
        attempt = view.attempt

        def done(_result: Any, error: Exception | None) -> None:
            if attempt != view.attempt:
                return  # a newer start took over, or the org was removed
            view.signing_in = False
            if error is not None:
                view.set_status(f"Not signed in to {self.org_name(org)}:\n{error}", restart=True, button="Sign in")
                return
            self.start_in(view, view.path, signed_in=True)

        self.invoker.run(lambda: self.client.sign_in(org), done)

    def pop_out(self, org: str, path: str = "/") -> None:
        """The org in its own window (the rail's Pop out, a ``?window=new`` link), at ``path``."""
        self.add_rail(org)
        win = QMainWindow()
        win.setWindowTitle(self.title_for(self.org_name(org)))
        win.resize(1200, 800)
        view = OrgView(org, self.profile(org), self.open_link, lambda: self.start_in(view, view.path))
        win.setCentralWidget(view)
        win.show()
        win.raise_()
        win.activateWindow()
        self.popouts.append(win)
        self.start_in(view, path)

    # -- tray: hide, or show and raise ------------------------------------------------

    def show_and_raise(self) -> None:
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        was_hidden = not self.isVisible()
        self.show()
        self.raise_()
        self.activateWindow()
        if was_hidden and self.current:
            org = self.current
            self.invoker.run(lambda: self.client.client_shown(org, True), lambda _r, _e: None)

    def hide_to_tray(self) -> None:
        """Hide the window (TGZR keeps running in the tray); the agent sees the view hidden."""
        self.hide()
        if self.current:
            org = self.current
            self.invoker.run(lambda: self.client.client_shown(org, False), lambda _r, _e: None)

    def changeEvent(self, e: Any) -> None:  # noqa: N802
        if e.type() == e.Type.ActivationChange and not self.isActiveWindow():
            self._deactivated_at = time.monotonic()
        super().changeEvent(e)

    def in_front(self) -> bool:
        """The window is the active one. A click on the tray icon may take the activation from
        it first (Windows' taskbar does): just before the click counts as in front too."""
        return self.isActiveWindow() or time.monotonic() - self._deactivated_at < TRAY_CLICK_DELAY

    def raise_or_hide(self) -> None:
        """The tray icon's click: hide the window when it is in front; otherwise (hidden,
        minimized, or behind other windows) show it and bring it to the front."""
        if self.isVisible() and not self.isMinimized() and self.in_front():
            self.hide_to_tray()
        else:
            self.show_and_raise()

    def toggle_visible(self) -> None:
        """Hide the window when it is shown; show and raise it when hidden or minimized."""
        if self.isVisible() and not self.isMinimized():
            self.hide_to_tray()
        else:
            self.show_and_raise()

    def toggle_rail(self) -> None:
        """Show or hide the org rail (remembered for the next start)."""
        hidden = not self.rail.isHidden()
        self.rail.setHidden(hidden)
        remember_rail_hidden(self.opts.home, hidden)

    def update_toggle_action(self) -> None:
        """Rebuild the tray menu: show/hide, one item per org (like the rail's
        buttons), Manage, the rail toggle and Quit."""
        menu = self.tray_menu
        menu.clear()
        shown = self.isVisible() and not self.isMinimized()
        self.toggle_action = menu.addAction("Hide TGZR" if shown else "Show TGZR", self.toggle_visible)
        menu.addSeparator()
        self.org_actions: dict[str, QAction] = {}
        for org in self.buttons:
            act = menu.addAction(self.display_name(org), lambda o=org: self.open_org(o))
            act.setCheckable(True)
            act.setChecked(org == self.current and self.stack.currentWidget() is not self.manage)
            act.setToolTip(org)
            self.org_actions[org] = act
        self.manage_action = menu.addAction("Manage…", self.open_manage)
        menu.addSeparator()
        self.rail_action = menu.addAction(
            "Show the org rail" if self.rail.isHidden() else "Hide the org rail", self.toggle_rail
        )
        self.rail_action.setVisible(not self.opts.single)  # --single: one org, never a rail
        menu.addAction("Quit", self.quit)

    def open_org(self, org: str) -> None:
        """A tray item: like the org's rail button, and the window comes up."""
        self.show_and_raise()
        self.select(org)

    def open_manage(self) -> None:
        """The tray's Manage: like the rail's ⚙ button, and the window comes up."""
        self.show_and_raise()
        self.show_manage()

    def on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:  # a left click
            self.raise_or_hide()

    def confirm_quit(self) -> bool:
        """The rail's Quit: a button is easier to hit by accident than the tray's menu item."""
        answer = QMessageBox.question(
            self,
            "Quit TGZR",
            "Quit TGZR? This closes every org.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        self.quit()
        return True

    def quit(self, force: bool = False) -> None:
        """The tray's Quit: close TGZR for good and stop the agent with its org clients
        (the close button only hides the window). The windows close at once; the process
        ends once the agent has exited, the "Closing TGZR" window showing what it waits for.
        ``force`` (a Ctrl-C): kill the org clients instead of stopping them cleanly."""
        if self.closing is not None:  # already quitting: Close now
            self.closing.force()
            return
        self._quitting = True
        for win in self.popouts:
            win.close()
        self.close()
        pid = agent_pid(self.opts.home)
        try:
            self.client.shutdown(force=force)
        except Exception as e:  # noqa: BLE001 - not started by `tgzr agent`, or gone: nothing to wait for
            say(f"the agent did not stop: {e}")
            pid = None
        if pid is None:
            QApplication.quit()
            return
        self.closing = ClosingWindow(self.client, self.events, pid, forced=force)
        self.closing.show()

    def interrupt(self) -> None:
        """A Ctrl-C in the terminal: quit, killing the org clients; a second one quits
        without waiting for the agent."""
        say("Ctrl-C")
        self.quit(force=True)

    def show_manage(self, tab: int | None = None) -> None:
        self.stack.setCurrentWidget(self.manage)
        if tab is not None:
            self.manage.tabs.setCurrentIndex(tab)
        self.manage.refresh()

    # -- links and agent events -------------------------------------------------------

    def known_orgs(self) -> list[str]:
        """The org URLs a link's host can match: the rail (only one with ``--single``), the
        home's orgs and the agent's clients, so an ``http://`` development org keeps its scheme."""
        known = list(self.buttons)
        try:
            known += [o.url for o in self.home.orgs()]
        except Exception:  # noqa: BLE001 - a damaged home: the rail and the agent still answer
            pass
        return [*known, *self.rows]

    def open_link(self, link: str) -> None:
        """Show the window at ``link``; an empty link only shows it (a second ``tgzr``).
        A ``?window=new`` link opens the org in its own window instead."""
        if not link:
            self.show_and_raise()
            return
        try:
            parsed = parse_link(link)
        except DeepLinkError as e:
            self.statusBar().showMessage(str(e), 10000)
            return
        org = parsed.org_url(self.known_orgs())
        if parsed.new_window:
            self.pop_out(org, parsed.client_path())
            return
        self.show_and_raise()
        self.select(org, parsed.client_path())

    def on_event(self, name: str, payload: dict[str, Any]) -> None:
        if name == "clients":
            self.on_clients(payload.get("clients") or [])
        elif name == "open":
            self.open_link(str(payload.get("link") or ""))
        elif name == "host":
            self.on_host(payload)

    def on_clients(self, rows: list[dict[str, Any]]) -> None:
        self.rows = {r["org"]: r for r in rows}
        for org, row in self.rows.items():
            if org in self.buttons:
                self.buttons[org].set_badge(row.get("badge"), str(row.get("state")))
            view = self.views.get(org)
            if view is None:
                continue
            state, origin = row.get("state"), str(row.get("origin") or "")
            if state in ("stopped", "starting") and row.get("message") == "restarting":
                view.set_status(f"Restarting {self.org_name(org)}…")
                view.restarting = True
            elif view.loaded and state in ("crashed", "stopped", "failed"):
                text = "stopped" + (f": {row['message']}" if row.get("message") else "")
                view.set_status(f"{self.org_name(org)} {text}", restart=True)
            elif state == "running" and origin and view.restarting:
                # restarted from the client (Packages, Updates): load the new one
                view.restarting = False
                self.invoker.run(
                    lambda o=org: self.client.client_link(o),
                    lambda url, error, v=view: v.load(url) if error is None else None,
                )
        self.manage.on_clients(rows)

    def on_host(self, req: dict[str, Any]) -> None:
        op, args, rid = req.get("op"), req.get("args") or {}, str(req.get("id"))
        name = self.org_name(str(req.get("org")))
        if op == "notify":
            self.tray.showMessage(str(args.get("title") or name), str(args.get("body") or ""))
        elif op == "open":
            target = str(args.get("target") or "")
            if target.startswith("tgzr:"):
                self.open_link(target)
            elif target.startswith(("http:", "https:")):
                QDesktopServices.openUrl(QUrl(target))
        elif op == "reveal":
            path = Path(str(args.get("path") or ""))
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path if path.is_dir() else path.parent)))
        elif op == "set_title":
            self.setWindowTitle(self.title_for(str(args.get("title") or "")))
        elif op in ("pick_files", "pick_folder"):
            if op == "pick_files":
                filters = ";;".join(str(f) for f in args.get("filters") or [])
                if args.get("multiple"):
                    result: Any = QFileDialog.getOpenFileNames(self, f"{name}: choose files", "", filters)[0]
                else:
                    one = QFileDialog.getOpenFileName(self, f"{name}: choose a file", "", filters)[0]
                    result = [one] if one else []
            else:
                result = QFileDialog.getExistingDirectory(self, f"{name}: choose a folder") or None
            self.invoker.run(lambda: self.client.host_reply(rid, result), lambda _r, _e: None)
        elif op == "approve_indexes":
            approved = self.approve_indexes(name, [str(i.get("url")) for i in args.get("indexes") or []])
            self.invoker.run(lambda: self.client.host_reply(rid, approved), lambda _r, _e: None)

    def approve_indexes(self, org_name: str, urls: list[str]) -> bool:
        """Ask the user to approve the package indexes an org's update waits for (V3-D26, a
        computer without a managing org). Here and not in the org's page: the page runs the
        org's packages, which must not approve an index by themselves. The agent, which chose
        ``urls``, approves them once the answer is yes."""
        self.show_and_raise()
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("TGZR")
        box.setTextFormat(Qt.TextFormat.PlainText)  # the addresses come from the org
        box.setText(f"The update of {org_name} installs packages from:\n\n" + "\n".join(urls))
        box.setInformativeText(
            "Packages run on this computer as you do. Approve only if you trust who publishes there. "
            "You can remove an approval in Manage > Publishers."
        )
        approve = box.addButton("Approve", QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is approve

    def closeEvent(self, e: Any) -> None:  # noqa: N802
        if not self._quitting and tray_available():
            # The close button hides to the tray; only the tray's Quit ends TGZR.
            e.ignore()
            self.hide_to_tray()
            return
        if self._quitting:  # the agent stops every client: the events stream shows how far
            super().closeEvent(e)
            return
        self.events.stop()
        for org in list(self.buttons):
            try:
                self.client.client_shown(org, False)
            except Exception:  # noqa: BLE001, S110 - the agent keeps the budget anyway
                pass
        super().closeEvent(e)


def hand_over(opts: DesktopOptions, client: Any) -> int:
    """The desktop is already open for this home: show it (at the link or org, if any)."""
    link = opts.raw_link or (f"tgzr://{urllib.parse.urlsplit(opts.org).netloc}" if opts.org else "")
    allow_foreground()
    if not client.desktop_open(link):
        print("tgzr: the desktop is already open for this home", file=sys.stderr)
    return 0


def run_window(opts: DesktopOptions, client: Any, directory_error: str = "") -> int:
    """Open the window (one desktop per home: a second one hands over to it).
    ``directory_error``: the org directory could not give this new home its default org
    (:mod:`.directory`); a dialog says so over Manage's "Add an org"."""
    (opts.home / "desktop").mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(opts.home / "desktop" / "desktop.lock"), timeout=0)
    try:
        lock.acquire()
    except Timeout:
        return hand_over(opts, client)
    try:
        app = cast(QApplication, QApplication.instance() or QApplication(sys.argv[:1]))
        app.setApplicationName("TGZR")
        app.setWindowIcon(app_icon())  # also the icon of pop-out windows and dialogs
        app.setQuitOnLastWindowClosed(False)  # the window hides to the tray; the tray's Quit ends TGZR
        window = MainWindow(opts, client)
        interrupts = watch_interrupts(window.interrupt)  # a Ctrl-C in the terminal quits, killing
        try:
            window.show()
            QTimer.singleShot(0, window.raise_)
            QTimer.singleShot(0, startup.shown)  # e.g. the first-run splash closes now
            if directory_error:
                QTimer.singleShot(0, lambda: window.directory_failed(directory_error))
            return int(app.exec())
        finally:
            interrupts.close()
    finally:
        lock.release()
