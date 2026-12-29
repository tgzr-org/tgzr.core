"""One org's UI: a NiceGUI single page application, a shell around the shown app.

* :func:`build_ui` registers the root page (the shell, :class:`ShellView`, and
  ``ui.sub_pages``) for a :class:`~.runtime.ClientRuntime`; :func:`create_app`
  puts it behind ``tgzr.libs.localserver``'s guard (V3-D29).
* Every page belongs to an app: ``/apps/<name>/...``; the client's own pages
  are the builtin ``manage`` app's.
* ``/``: the launcher app's main page (the builtin ``apps`` until an app calls
  ``shell.set_launcher_app(name)``).
* ``/signed-out``: a state of the shell: **Sign in** (asks the agent, which
  opens the system browser once for every client of the org) or **Retry**.
* ``/_tgzr/context/<entity id>``: the desktop's deep link: sets the context, then shows ``/``.
* ``POST /_tgzr/shutdown`` (the agent's link-secret bearer): stop cleanly.

The shell: header (org, shown app, back / home / app switcher, every app's
``@header`` items, among them the ``manage`` app's context picker, the shown
app's ``@header_menu``, the user's card), left drawer (the shown app's titled
pages), right drawer (one tab per app with a ``@right_panel``) and floating
toggles; each app's ``ShellLayout`` gives the defaults.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from nicegui import core as nicegui_core
from nicegui import ui
from packaging.version import InvalidVersion, Version
from tgzr.edge.nice_client.app_manager import call
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.live import LiveClient
from tgzr.edge.nice_client.manage import ThemeDocument
from tgzr.edge.nice_client.plugins import CLIENT_API_VERSION
from tgzr.edge.nice_client.runtime import SIGNED_OUT, TITLE, ClientRuntime, current_path, io
from tgzr.edge.nice_client.session import AnotherPerson, NotSignedIn, OrgUnavailable, Profile, QueryFailed
from tgzr.edge.nice_client.shell import PanelState
from tgzr.edge.nice_client.user_documents import DocumentInvalid, DocumentPush, DocumentSync, UserDocument
from tgzr.libs.localserver import LaunchTokens, LocalAccessGuard, Principal, Secrets
from tgzr.libs.localserver.stop_notice import stop_notice_head
from tgzr.libs.nice.layout.resize_handle import resize_handle
from tgzr.libs.nice.tools.themes import Theme, ThemeError, ThemeManager, available_themes
from tgzr.orgs.contract.builtins import avatar

log = logging.getLogger("tgzr.edge.nice_client.ui")

_PANELS = ("left_drawer", "header", "right_drawer")

GIVE_UP_AFTER = 60.0  # seconds: a page whose client died without notice stops reconnecting (D66)
STOPPED_MESSAGE = "This TGZR client has stopped. Open the org again in TGZR."
LOST_MESSAGE = "Lost the connection to this TGZR client. If it has stopped, open the org again in TGZR."
START_AGAIN = "Signed in. TGZR opens again for you..."
CONTEXT_LINK = "/_tgzr/context"
SHUTDOWN_PATH = "/_tgzr/shutdown"


def incompatibility(info: dict[str, Any], org_url: str) -> str | None:
    """Why this client cannot use the org whose ``/info`` this is, or None: the org's client
    API has another major version than this client's."""
    theirs = str(info.get("client_api") or "")
    try:
        org_major = Version(theirs).major
    except InvalidVersion:
        org_major = 0  # it does not say: older than any this client can use
    ours = Version(CLIENT_API_VERSION).major
    if org_major == ours:
        return None
    advice = "Ask the org's admin to upgrade it." if org_major < ours else "Update TGZR to open it."
    name = info.get("organization") or "This org"
    return f"{name} ({org_url}) runs tgzr {info.get('version') or '(unknown)'}, which this client can't use. {advice}"


def load_theme_manager(
    document: UserDocument[ThemeDocument],
    *,
    default_theme: str | None = None,
    builtins: Iterable[Theme] | None = None,
) -> ThemeManager:
    """The client's themes, restored from the ``manage/theme`` user document
    (D62) and saved there on each change; another machine's change applies to
    the open pages. The read-only themes are the built-ins and the installed
    packages' (V3-D41); the config loads leniently, so installing or removing a
    theme package never loses the user's own themes. ``default_theme`` (the
    branding's) is the theme a user starts with. A document that is not a valid
    config never stops the client: the defaults are used, and it is replaced on
    the next change."""
    applying = False
    readonly = tuple(builtins) if builtins is not None else available_themes()

    def make(config: Any = None, on_change: Any = None) -> ThemeManager:
        manager = ThemeManager(
            config, on_change=on_change, builtins=readonly, default_theme=default_theme, lenient=True
        )
        for notice in manager.notices:
            log.info("themes: %s", notice)
        return manager

    def store(config: dict[str, Any]) -> None:
        if not applying:
            document.save(ThemeDocument(config=config))

    try:
        config = document.load().config
    except DocumentInvalid as e:
        log.warning("ignoring the theme config (using the default theme): %s", e)
        config = None
    try:
        manager = make(config, store)
    except ThemeError as e:
        log.warning("ignoring the theme config (using the default theme): %s", e)
        manager = make(None, store)

    def pulled(value: ThemeDocument) -> None:
        nonlocal applying
        applying = True
        try:
            manager.load(value.config if value.config is not None else make().config, lenient=True)
        except ThemeError as e:
            log.warning("ignoring the theme config received from the org: %s", e)
        finally:
            applying = False

    document.on_change(pulled)
    return manager


def _in_event_loop(fn: Callable[[], None]) -> None:
    """Run ``fn`` in NiceGUI's event loop (now, when the loop is not running)."""
    loop = nicegui_core.loop
    if loop is not None and loop.is_running():
        loop.call_soon_threadsafe(fn)
    else:
        fn()


def prepare(rt: ClientRuntime, *, give_up_after: float | None = GIVE_UP_AFTER) -> None:
    """Wire the runtime's UI services: themes, branding, stop notice, the
    user documents' sync and live push. ``rt.apps`` must be set up."""
    from tgzr.libs.nice.branding import get_branding

    apps = rt.require_apps()
    manage_app = apps.get_app("manage")
    rt.stop_notice = stop_notice_head(give_up_after=give_up_after, lost_message=LOST_MESSAGE)
    if rt.branding is None:
        rt.branding = get_branding()
    if rt.theme_manager is None:  # after the branding: it names the default theme
        rt.theme_manager = load_theme_manager(
            manage_app.theme_document,  # type: ignore[attr-defined]
            default_theme=rt.branding.default_theme,
        )
    if rt.session is not None:
        if rt.document_sync is not None:
            rt.document_sync.cancel()
        sync = rt.document_sync = DocumentSync(apps.documents, rt.session, lambda: apps.apps, dispatch=_in_event_loop)
        apps.documents.on_local_change = sync.request
        # The client's one SSE subscription: user documents and the apps' @on_org_events (V3-D45).
        push = rt.document_push = DocumentPush(
            rt.session,
            sync,
            handlers=lambda: [h for a in apps.apps for h in a.org_event_handlers],
            dispatch=_in_event_loop,
        )

        # The live channel (V3-D77): typing and presence for the apps' @on_live.
        if rt.live is not None:
            rt.live.stop()
        live = rt.live = LiveClient(
            rt.session,
            handlers=lambda: [h for a in apps.apps for h in a.live_handlers],
            dispatch=_in_event_loop,
        )

        def on_change(signed_in: bool) -> None:
            push.follow(signed_in)
            live.follow(signed_in)
            if signed_in:
                sync.request(0)

        rt.session.on_change = on_change


CATCH_ALL = "/{_:path}"


class _CatchAllLast(list):  # type: ignore[type-arg]
    """A router's routes that keep the catch-all page last.

    Starlette tries routes in order: a route added after the catch-all (an
    app's ``nicegui.app.add_static_file`` while a page draws, a media file)
    would never be reached, and its URL would get the shell page instead."""

    def _first_catch_all(self) -> int:
        return next((i for i, r in enumerate(self) if getattr(r, "path", None) == CATCH_ALL), len(self))

    def append(self, route: Any) -> None:
        if getattr(route, "path", None) == CATCH_ALL:
            super().append(route)
        else:
            super().insert(self._first_catch_all(), route)

    def insert(self, index: Any, route: Any) -> None:
        super().insert(min(index, self._first_catch_all()), route)

    def extend(self, routes: Any) -> None:
        for r in routes:
            self.append(r)


def keep_catch_all_last(router: Any) -> None:
    """Make every route added to ``router`` from now on go before the catch-all page."""
    if not isinstance(router.routes, _CatchAllLast):
        router.routes = _CatchAllLast(router.routes)


def build_ui(rt: ClientRuntime) -> None:
    """Register the client's pages for ``rt`` (its apps set up, :func:`prepare` done)."""
    apps = rt.require_apps()
    keep_catch_all_last(nicegui_core.app.router)

    @ui.page("/")
    @ui.page(CATCH_ALL)
    async def root() -> None:
        if rt.stop_notice:
            ui.add_head_html(rt.stop_notice)
        if rt.branding is not None:
            rt.branding.apply()
        if rt.theme_manager is not None:
            rt.theme_manager.apply()
        view = ShellView(rt)
        ui.context.client.tgzr_shell = view  # type: ignore[attr-defined]
        # Send the page (with its "Starting..." overlay) first: asking the agent for a token
        # can take long (a sign-in waiting for the browser holds the org's token lock), and
        # NiceGUI gives up on a page that is not built within its response_timeout (3 s).
        await ui.context.client.connected()
        await view.refresh()
        if view.incompatible:
            view.incompatible_page()
            return
        with ui.column().classes("w-full p-4"):
            ui.sub_pages(
                {
                    "/": view.launcher_page,
                    SIGNED_OUT: view.signed_out_page,
                    CONTEXT_LINK + "/{entity_id}": view.context_link,
                }
                | apps.routes(view.enter_app)
            ).classes("w-full")
        await apps.connect()


def create_app(
    rt: ClientRuntime,
    *,
    launch_tokens: LaunchTokens,
    allowed_hosts: set[str],
    cookie_name: str,
    link_secret: str | None = None,
    cookie_secret: str | None = None,
    give_up_after: float | None = GIVE_UP_AFTER,
    frame_ancestors: tuple[str, ...] = (),
) -> FastAPI:
    """The client's ASGI app: NiceGUI behind the local access guard.

    ``link_secret``: the agent's bearer for ``GET /_tgzr/launch-link`` and
    ``POST /_tgzr/shutdown`` (``TGZR_CLIENT_LINK_SECRET``). ``cookie_secret``:
    kept across ``--reload`` restarts."""
    prepare(rt, give_up_after=give_up_after)
    build_ui(rt)
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    secrets = Secrets()
    if link_secret:
        secrets.add(Principal("process", "agent"), link_secret)

    @app.post(SHUTDOWN_PATH)
    async def shutdown(request: Request) -> JSONResponse:
        principal = request.scope.get("state", {}).get("principal")
        if principal is None or principal.kind != "process":
            return JSONResponse({"error": "the agent only"}, status_code=403)
        if rt.stop is not None:
            asyncio.get_running_loop().call_later(0.1, rt.stop)
        return JSONResponse({"ok": True})

    ui.run_with(
        app,
        title=TITLE,
        favicon=rt.branding.favicon() if rt.branding else None,
        show_welcome_message=False,
        reconnect_timeout=30,
    )
    base = f"http://{sorted(allowed_hosts)[0]}"
    app.add_middleware(
        LocalAccessGuard,  # type: ignore[arg-type]
        allowed_hosts=allowed_hosts,
        secrets=secrets,
        launch_tokens=launch_tokens,
        cookie_name=cookie_name,
        cookie_secret=cookie_secret,
        frame_ancestors=frame_ancestors,
        app_name=f"{TITLE} ({rt.org_url})",
        relaunch_hint="open the org again in TGZR",
        link_secret=link_secret,
        link_url=(lambda: f"{base}/?launch={launch_tokens.issue()}") if link_secret else None,
    )
    return app


# -- shell ----------------------------------------------------------------------


LEFT_DRAWER_WIDTH = 220  # px: Quasar's default (300) is wide for the apps' navigation
RIGHT_DRAWER_WIDTH = 300
DRAWER_MIN_WIDTH = 160
DRAWER_MAX_WIDTH = 640


class ShellView:
    """One window's shell: header, drawers and toggles, built once per page load."""

    def __init__(self, rt: ClientRuntime) -> None:
        self.rt = rt
        self.shell = rt.require_apps().shell
        self.app: NiceApp | None = None  # the app whose page is shown

        self.signed_in = False
        self.incompatible: str | None = None  # why this client cannot use the org (refresh)
        self.presenting = False  # set_presenting: the header, drawers and toggles hidden, not remembered
        self._render_lock = asyncio.Lock()
        self._render_generation = 0

        # Shown until the first page is entered: signing in and asking the org
        # take a moment, and the user is told what is happening.
        with (
            ui.column()
            .classes("fixed inset-0 z-[5000] items-center justify-center gap-4")
            .mark("loading") as self.loading
        ):
            ui.spinner(size="3em")
            self.loading_message = ui.label("Starting...").classes("text-lg opacity-80").mark("loading-message")

        # Three equal columns: the navigation buttons stay centered over a third
        # of the header, whatever the apps render on the right.
        with (
            ui.header(value=False)
            .classes("items-center p-2 gap-4")
            .style("display: grid; grid-template-columns: repeat(3, minmax(0, 1fr))")
            .mark("shell-header") as self.header
        ):
            with ui.row().classes("items-center gap-1 no-wrap min-w-0 p-0"):
                # with ui.row().classes('bg-gray-800 rounded'):
                if rt.branding is not None:
                    rt.branding.logo("w-[5em]")
                self.org_label = ui.label("").classes("text-lg font-medium truncate").mark("org")
                ui.label("/").classes("text-lg opacity-60")
                self.app_title = ui.label("").classes("text-lg truncate").mark("app-title")

            with ui.row().classes("items-center justify-around no-wrap w-full").mark("nav-buttons"):
                ui.icon("arrow_back_ios").classes("hover:cursor-pointer p-4").on("click", ui.navigate.back).mark(
                    "nav-back"
                )
                ui.icon("radio_button_unchecked").classes("hover:cursor-pointer p-4").on(
                    "click", lambda: ui.navigate.to("/")
                ).mark("nav-home")
                # A click opens the menu, a double click goes to the app shown before this one.
                apps_icon = ui.icon("crop_square").classes("hover:cursor-pointer select-none p-4").mark("nav-apps")
                with apps_icon.on("dblclick", self.previous_app):
                    # Closed by the browser: the page an item opens draws the items again, and a
                    # deleted item no longer closes its menu.
                    self.switcher = ui.menu().props("auto-close").mark("app-switcher")

            # The apps' items wrap (the header grows: Quasar's layout moves the page and
            # the drawers down with it); the menu and the avatar stay at the end.
            with ui.row().classes("items-center justify-end gap-2 no-wrap min-w-0"):
                self.app_header = (
                    ui.row().classes("items-center justify-end gap-2 flex-wrap min-w-0").mark("app-header")
                )

                with (
                    ui.button(icon="more_vert")
                    .classes("text-secondary shrink-0")
                    .props("flat round dense")
                    .mark("app-menu-button") as self.app_menu_button
                ):
                    self.app_menu = ui.menu().mark("app-menu")
                self.app_menu_button.set_visibility(False)

                with ui.button().props("round dense flat padding=0").classes("shrink-0").mark("avatar") as self.avatar:
                    self.avatar_face = ui.element("div")  # the user's picture, or their initial
                    self.user_card = ui.menu().mark("user-card")

        # Both drawers are resizable: a handle on the inner edge sets Quasar's ``width``
        # (pixels). The widths are this window's, until the client restarts.
        self.drawer_widths = {"left_drawer": LEFT_DRAWER_WIDTH, "right_drawer": RIGHT_DRAWER_WIDTH}
        with ui.left_drawer(value=False).props("bordered").mark("shell-left") as self.left_drawer:
            self.left_drawer.props["width"] = LEFT_DRAWER_WIDTH  # a number, as Quasar expects
            resize_handle(
                lambda w: self.resize_drawer("left_drawer", w),
                edge="right",
                target=".q-drawer",
                min_width=DRAWER_MIN_WIDTH,
                max_width=DRAWER_MAX_WIDTH,
            ).mark("resize-left_drawer")
            self.nav = ui.column().classes("w-full gap-1")

        # No padding of the drawer's own (NiceGUI gives 1rem, and the tab panel as much again):
        # each panel has a small one and fills the drawer's height, so an app's panel can size
        # itself with h-full and never makes the drawer scroll. Raised (a shadow on the page) so
        # its panels read apart from the page; a theme without shadows keeps only the border.
        with (
            ui.right_drawer(value=False)
            .props("bordered elevated")
            .classes("!p-0")
            .mark("shell-right") as self.right_drawer
        ):
            self.right_drawer.props["width"] = RIGHT_DRAWER_WIDTH
            resize_handle(
                lambda w: self.resize_drawer("right_drawer", w),
                edge="left",
                target=".q-drawer",
                min_width=DRAWER_MIN_WIDTH,
                max_width=DRAWER_MAX_WIDTH,
            ).mark("resize-right_drawer")
            with ui.row().classes("w-full h-full no-wrap gap-0"):
                self.right_panels = ui.tab_panels().classes("grow h-full").mark("right-panels")
                self.right_tabs = ui.tabs().props("vertical dense switch-indicator").mark("right-tabs")
                self.right_panels.bind_value(self.right_tabs, "value")

        self.right: dict[str, tuple[ui.tab, ui.tab_panel]] = {}
        for a in self.rt.require_apps().with_right_panel():
            with self.right_tabs:
                tab = ui.tab(a.name, label="", icon=a.icon).tooltip(a.title).mark(f"right-tab-{a.name}")
            with self.right_panels:
                panel = ui.tab_panel(tab).classes("h-full !p-2").mark(f"right-panel-{a.name}")
            self.right[a.name] = (tab, panel)
        if self.right:
            self.right_tabs.set_value(next(iter(self.right)))

        self.toggles: dict[str, ui.button] = {}
        with ui.column().classes("w-full p-2"):
            with ui.page_sticky("top-left", x_offset=4, y_offset=4).classes("z-10"):
                self.toggles["left_drawer"] = (
                    ui.button(icon="menu", on_click=lambda: self.toggle("left_drawer"))
                    .props("flat round dense size=sm")
                    .mark("toggle-left_drawer")
                )
            ui.space()
            self.toggles["header"] = (
                ui.button(icon="expand_less", on_click=lambda: self.toggle("header"))
                .props("flat round dense size=sm")
                .classes("z-10")
                .classes("fixed left-1/2 -translate-x-1/2")
                .mark("toggle-header")
            )
            ui.space()
            with ui.page_sticky("top-right", x_offset=4, y_offset=4).classes("z-10"):
                self.toggles["right_drawer"] = (
                    ui.button(icon="view_sidebar", on_click=lambda: self.toggle("right_drawer"))
                    .props("flat round dense size=sm")
                    .mark("toggle-right_drawer")
                )

        for panel_name in _PANELS:
            self._element(panel_name).on_value_change(lambda e, name=panel_name: self._remember(name, e.value))
        self.show(None)

    # -- loading ------------------------------------------------------------

    def step(self, message: str) -> None:
        """Say what the page is waiting for (while it is loading)."""
        if self.loading.visible:
            self.loading_message.set_text(message)

    def loaded(self) -> None:
        self.loading.set_visibility(False)

    # -- panels -------------------------------------------------------------

    def _element(self, name: str) -> Any:
        return {"header": self.header, "left_drawer": self.left_drawer, "right_drawer": self.right_drawer}[name]

    def _remember(self, name: str, value: bool) -> None:
        if self.app is not None and self.signed_in and not self.presenting:
            setattr(self.shell.panels(self.app), name, bool(value))

    def resize_drawer(self, name: str, width: int) -> None:
        """A drawer's handle was dragged: Quasar's layout follows its ``width`` prop."""
        self.drawer_widths[name] = width
        drawer = self.left_drawer if name == "left_drawer" else self.right_drawer
        drawer.props["width"] = width

    def toggle(self, name: str) -> None:
        self._element(name).toggle()

    def show_right_panel(self, app_name: str) -> bool:
        """Open the right drawer on ``app_name``'s tab (client API 3.6). False when that app
        has no right panel, or the panels are hidden (signed out, presenting)."""
        if app_name not in self.right or self.presenting or not self.signed_in or self.app is None:
            return False
        self.right_tabs.set_value(app_name)
        if not self.right_drawer.value:
            self.right_drawer.value = True
            self._remember("right_drawer", True)
        return True

    def set_presenting(self, on: bool) -> None:
        """Hide the header, the drawers and their toggles (a slide show, a full-page
        view), or show them again as they were. Not remembered: the app's panel
        states stay those the user chose."""
        if on == self.presenting:
            return
        self.presenting = on
        if on:
            for name in _PANELS:
                self._element(name).value = False
            for toggle in self.toggles.values():
                toggle.set_visibility(False)
        else:
            self.apply_panels()

    def apply_panels(self) -> None:
        """Show the shown app's panel states and toggles (or hide everything when signed out)."""
        visible = self.signed_in and self.app is not None
        for name in _PANELS:
            el = self._element(name)
            el.set_visibility(visible)
            toggle = self.toggles.get(name)
            if toggle is not None:
                toggle.set_visibility(visible and getattr(self.app.layout, name).toggle)  # type: ignore[union-attr]
            if visible:
                el.value = getattr(self.panels(), name)
            else:  # closed, not only hidden: an open drawer keeps its room in the layout.
                el.value = False  # Signed out: not remembered, the app's panels come back as they were

    def panels(self) -> PanelState:
        assert self.app is not None
        return self.shell.panels(self.app)

    # -- apps ---------------------------------------------------------------

    async def enter_app(self, app: NiceApp) -> bool:
        """Before one of ``app``'s pages: its panels, drawer and menu, then every
        app's header and right panel. Signed out: go to the signed-out page (False)."""
        if not self.signed_in:
            await self.refresh()  # signed in since the window opened (another client, a resumed session)
            if self.incompatible:  # the org changed since the window opened
                ui.navigate.reload()
                return False
            if not self.signed_in:
                ui.navigate.to(SIGNED_OUT)
                return False

        path = current_path()
        self.shell.visit(app, ui.context.client.sub_pages_router.current_path)
        self.show_switcher()

        if app is not self.app:
            self.presenting = False  # another app: its own panels (apply_panels below)
            self.app = app
            self.app_title.set_text(app.title)
            self.apply_panels()
            self.app_menu.clear()
            self.app_menu_button.set_visibility(bool(app.header_menu_handlers))
            if app.header_menu_handlers:
                with self.app_menu:
                    await self.rt.require_apps().render_header_menu(app)

        self.show_nav(app, path)
        self.step(f"Opening {app.title}...")
        await self.render_slots(app, path)
        self.loaded()
        return True

    def show_nav(self, app: NiceApp, path: str) -> None:
        self.nav.clear()
        with self.nav:
            with ui.row().classes("items-center gap-2 no-wrap px-2 pb-2"):
                ui.icon(app.icon).classes("text-xl opacity-70")
                ui.label(app.title).classes("text-lg").mark("nav-title")
            for info in app.nav_pages():
                url = app.url(info.path)
                link = (
                    ui.link(info.title or "", url)
                    .classes("px-2 py-1 rounded no-underline text-inherit")
                    .mark(f"nav-{app.name}{info.path}")
                )
                if url == path:
                    link.classes("bg-primary/10 font-medium")

    async def render_slots(self, shown: NiceApp, path: str) -> None:
        """Re-render every app's header items and right panels for the page shown now.
        Renders run one at a time, and one that a newer page made outdated is skipped."""
        self._render_generation += 1
        generation = self._render_generation
        async with self._render_lock:
            if generation != self._render_generation:
                return
            manager = self.rt.require_apps()
            self.app_header.clear()
            with self.app_header:
                await manager.render_header(shown, path)
            for name, (tab, panel) in self.right.items():
                tab.clear()
                panel.clear()
                with panel:
                    await manager.render_right_panel(manager.get_app(name), tab, shown, path)

    def show_switcher(self) -> None:
        """Home, then the apps visited since the client started, in visit order: each opens
        where it was left."""
        self.switcher.clear()
        visited = self.shell.visited()
        with self.switcher:
            ui.menu_item("Home", on_click=lambda: ui.navigate.to("/")).mark("switch-home")
            if visited:
                ui.separator()
            for a in visited:
                with ui.menu_item(on_click=lambda _e=None, a=a: self.open_app(a)).mark(f"switch-{a.name}"):
                    with ui.row().classes("items-center gap-2 no-wrap"):
                        ui.icon(a.icon)
                        ui.label(a.title)

    def open_app(self, app: NiceApp) -> None:
        """``app`` where it was left."""
        ui.navigate.to(self.shell.address(app))

    def previous_app(self) -> None:
        """The app shown before this one, where it was left (again: back to this one)."""
        self.switcher.run_method("hide")  # the first click opened it; whatever the second one did
        app = self.shell.previous(self.app)
        if app is not None:
            self.open_app(app)

    # -- pages owned by the shell -------------------------------------------

    async def launcher_page(self) -> None:
        launcher, error = self.shell.resolve_launcher()
        if not await self.enter_app(launcher):
            return
        if error:
            ui.label(f"{error}: showing the apps instead.").classes("text-negative").mark("launcher-error")
        await call(launcher.pages["/"].handler)

    async def context_link(self, entity_id: str) -> None:
        """``tgzr://<org>/context/<id>``: set the context, show ``/``."""
        from tgzr.orgs.contract.builtins import entities

        s = self.rt.require_session()
        try:
            chain = await io(s.q, entities.path, {"id": entity_id})
        except (QueryFailed, OrgUnavailable) as e:
            self.loaded()
            ui.label(f"This link's context cannot be opened: {e}").classes("text-negative").mark("context-link-error")
            return
        except NotSignedIn:
            self.rt.signed_out()
            return
        row = chain[-1]
        entity = EntityRef.from_row(row, " / ".join(r.code for r in chain))
        self.rt.context.set(entity)
        ui.navigate.to("/")

    def incompatible_page(self) -> None:
        """Instead of every page: nothing of this org would work in this client."""
        self.loaded()
        with ui.column().classes("w-full items-center justify-center min-h-[60vh]"):
            with ui.card().classes("w-[32rem] p-6 gap-4 items-stretch"):
                ui.label(TITLE).classes("text-xl self-center")
                ui.label(self.incompatible or "").classes("self-center").mark("org-incompatible")
                ui.button("Retry", on_click=lambda _e=None: ui.navigate.reload()).mark("incompatible-retry")

    async def signed_out_page(self) -> None:
        s = self.rt.session
        if s is not None and await io(s.signed_in):
            ui.navigate.to("/")
            return
        self.loaded()
        self.show(None)
        if s is not None and s.another_person:
            ui.label(START_AGAIN).classes("w-full text-center pt-20 text-lg").mark("another-person")
            return
        with ui.column().classes("w-full items-center justify-center min-h-[60vh]"):
            with ui.card().classes("w-[32rem] p-6 gap-4 items-stretch"):
                ui.label(TITLE).classes("text-xl self-center")
                ui.label(f"You are not signed in to {self.rt.org_url}.").classes("self-center").mark("signed-out")
                ui.label("Sign in opens your browser, once for every TGZR client of this org.").classes(
                    "opacity-70 self-center"
                )
                error = ui.label("").classes("text-negative").mark("retry-error")
                # Each click starts a new browser sign-in, which cancels the one still waiting
                # (the provider may never come back, e.g. when it refuses the redirect URI):
                # only the latest attempt's answer is shown.
                attempt = {"n": 0}

                async def sign_in() -> None:
                    if s is None:
                        error.set_text("This client has no org session.")
                        return
                    attempt["n"] += 1
                    mine = attempt["n"]
                    error.set_text("Waiting for the sign-in in your browser...")
                    cancel.set_visibility(True)
                    try:
                        await io(s.sign_in)
                    except AnotherPerson:
                        cancel.set_visibility(False)
                        error.set_text(START_AGAIN)
                        return
                    except (OrgUnavailable, NotSignedIn) as e:
                        if attempt["n"] == mine:  # not replaced by a newer sign-in or Cancel
                            cancel.set_visibility(False)
                            error.set_text(f"Sign-in failed: {e}")
                        return
                    cancel.set_visibility(False)
                    await enter()

                async def enter() -> None:
                    """Signed in: show the org. A failure must not leave the page waiting."""
                    try:
                        await self.refresh()
                    except Exception as e:  # noqa: BLE001
                        log.exception("signed in, but the org could not be opened")
                        error.set_text(f"Signed in, but the org could not be opened: {type(e).__name__}: {e}")
                        return
                    ui.navigate.to("/")

                async def cancel_sign_in() -> None:
                    attempt["n"] += 1
                    cancel.set_visibility(False)
                    error.set_text("Sign-in cancelled.")
                    if s is not None:
                        try:
                            await io(s.cancel_sign_in)
                        except (OrgUnavailable, NotSignedIn) as e:
                            error.set_text(f"Could not cancel the sign-in: {e}")

                async def retry() -> None:
                    if s is not None and await io(s.signed_in):
                        await enter()
                        return
                    error.set_text("Still not signed in.")

                ui.button("Sign in", on_click=sign_in).props("color=primary").mark("sign-in")
                cancel = ui.button("Cancel", on_click=cancel_sign_in).props("flat").mark("sign-in-cancel")
                cancel.set_visibility(False)
                ui.button("Retry", on_click=retry).mark("retry")

    # -- session ------------------------------------------------------------

    async def refresh(self) -> None:
        """Show the signed-in state, or hide the shell. An org this client cannot use sets
        :attr:`incompatible`, before anyone is asked to sign in."""
        s = self.rt.session
        if s is None:  # tests, and development without an org session
            self.show({"organization": "", "url": self.rt.org_url})
            return
        self.step(f"Connecting to {self.rt.org_url}...")
        info: dict[str, Any] | None = None
        try:
            info = await io(s.public_info)
        except OrgUnavailable as e:
            log.info("the org's /info is not readable: %s", e)
        self.incompatible = incompatibility(info, self.rt.org_url) if info is not None else None
        if self.incompatible:
            log.warning("%s", self.incompatible)
            self.show(None)
            return
        self.step(f"Signing in to {self.rt.org_url}...")
        if not await io(s.signed_in):
            self.show(None)
            return
        org = {"organization": "unreachable", "url": self.rt.org_url}
        try:
            self.step(f"Connecting to {self.rt.org_url}...")
            info = info or await io(s.org_info)
            org["organization"] = info.get("organization", "")
            me = await io(s.me_cached)
        except NotSignedIn:
            self.show(None)
            return
        except (OrgUnavailable, QueryFailed) as e:  # down, or not a member: Manage's pages say why
            log.info("org unavailable: %s", e)
            self.show(org)
            return
        profile = Profile.from_me(me)
        picture = await io(sync_avatar, s, profile)
        self.show(org, profile, picture)

    def show(self, org: dict[str, Any] | None, profile: Profile | None = None, picture: str | None = None) -> None:
        self.signed_in = org is not None
        self.org_label.set_text(org["organization"] if org else "")
        name = profile.display_name if profile else ""
        self.avatar_face.clear()
        with self.avatar_face, ui.element("div").classes("relative"):
            if picture:
                with ui.avatar(size="32px").mark("avatar-picture"):
                    ui.image(picture)
            else:
                ui.avatar((name[:1] or "?").upper(), color="white", text_color="primary", size="32px").mark(
                    "avatar-initial"
                )
            if org is not None:
                self.presence_dot = (
                    ui.element("span")
                    .classes("absolute bottom-0 right-0 w-2.5 h-2.5 rounded-full border border-white")
                    .mark("avatar-presence")
                )
                self.show_mode()
        self.user_card.clear()
        if org is not None:
            with self.user_card, ui.card().classes("gap-1 p-4 min-w-[16rem]"):
                if profile is not None:
                    with ui.row().classes("w-full items-center gap-1 no-wrap"):
                        ui.label(name).classes("text-lg").mark("display-name")
                        if profile.member and self.rt.session is not None:
                            edit = ui.button(icon="edit", on_click=self.edit_name).props("flat round dense size=sm")
                            edit.tooltip("Your name in this org").mark("display-name-edit")
                    ui.label(f"Groups: {', '.join(profile.groups) or 'none'}").classes("text-sm").mark("user-groups")
                ui.label(f"{org['organization']} ({org['url']})").classes("text-sm opacity-70")
                ui.separator()
                self.presence_box = ui.column().classes("w-full gap-1").mark("presence-modes")
                self.show_mode()
                if self.rt.session is not None:
                    ui.button("Sign out", icon="logout", on_click=self.sign_out).props("flat bordered").classes(
                        "w-full"
                    ).mark("sign-out")
            self.show_switcher()
        self.apply_panels()

    async def edit_name(self) -> None:
        """What everyone sees the user as in this org."""
        s = self.rt.session
        if s is None:
            return
        with ui.dialog() as dialog, ui.card().classes("w-96 max-w-full gap-2").mark("display-name-dialog"):
            ui.label("Your name in this org").classes("text-h6")
            box = ui.input(value=s.profile().display_name).props("autofocus maxlength=60").classes("w-full")
            box.mark("display-name-input")
            ui.label("Everyone in the org sees it. Leave it empty to use the name of your account.").classes(
                "text-sm opacity-70"
            )
            error = ui.label().classes("text-negative text-sm")

            async def save() -> None:
                send.disable()
                try:
                    await io(s.set_display_name, box.value or "")
                except Exception as e:  # noqa: BLE001 - said in the dialog
                    error.set_text(str(e))
                    send.enable()
                    return
                dialog.submit(True)

            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
                send = ui.button("Save", on_click=save).mark("display-name-save")
        saved = await dialog
        if not dialog.is_deleted:
            dialog.delete()
        if saved:
            await self.refresh()

    # -- presence mode and silenced notifications (V3-D82) ------------------------------

    def show_mode(self) -> None:
        """The avatar's dot and the user card's switches, for the current mode."""
        live = self.rt.live
        mode = live.current_mode() if live is not None else "online"
        until = live.mode_until if live is not None else None
        dot = getattr(self, "presence_dot", None)
        if dot is not None:
            dot.classes(
                replace=f"absolute bottom-0 right-0 w-2.5 h-2.5 rounded-full border border-white {MODE_DOT[mode]}"
            )
            dot.props(f'data-mode="{mode}"')
        box = getattr(self, "presence_box", None)
        if box is None:
            return
        box.clear()
        with box:
            ui.label("Presence").classes("text-xs uppercase opacity-60")
            for value, label, hint in PRESENCE_MODES:
                current = value == mode
                with ui.row().classes("w-full items-center gap-2 no-wrap").mark(f"presence-{value}"):
                    ui.element("span").classes(f"w-2.5 h-2.5 rounded-full {MODE_DOT[value]}")
                    with ui.column().classes("gap-0 grow"):
                        ui.label(label).classes("text-sm" + (" font-bold" if current else ""))
                        text = f"until {_clock(until)}" if current and until else hint
                        ui.label(text).classes("text-xs opacity-60")
                    if value == "online":
                        if not current:
                            ui.button("Set", on_click=lambda _e=None: self.set_mode("online")).props(
                                "flat dense no-caps size=sm"
                            ).mark("presence-set-online")
                    else:
                        for hours in MODE_HOURS:
                            ui.button(
                                f"{hours} h", on_click=lambda _e=None, v=value, h=hours: self.set_mode(v, h)
                            ).props("flat dense no-caps size=sm").mark(f"presence-{value}-{hours}")
            ui.separator()
            silenced = self.rt.notifications_silenced()
            with ui.row().classes("w-full items-center gap-2 no-wrap").mark("silence"):
                ui.icon("notifications_off" if silenced else "notifications", size="sm").classes("opacity-70")
                with ui.column().classes("gap-0 grow"):
                    ui.label("Notifications").classes("text-sm")
                    hint = f"silenced until {_clock(self.rt.notifications_silenced_until)}" if silenced else "on"
                    ui.label(hint).classes("text-xs opacity-60").mark("silence-state")
                if silenced:
                    ui.button("Resume", on_click=lambda _e=None: self.silence(None)).props(
                        "flat dense no-caps size=sm"
                    ).mark("silence-resume")
                else:
                    for hours in MODE_HOURS:
                        ui.button(f"{hours} h", on_click=lambda _e=None, h=hours: self.silence(h)).props(
                            "flat dense no-caps size=sm"
                        ).tooltip(f"Silence every app's notifications for {hours} h").mark(f"silence-{hours}")

    async def set_mode(self, mode: str, hours: int | None = None) -> None:
        until = time.time() + hours * 3600 if hours else None
        live, session = self.rt.live, self.rt.session
        try:
            if live is not None:
                await io(live.set_mode, mode, until)
            elif session is not None:
                await io(session.live_set_presence, mode, until)
        except Exception as e:  # noqa: BLE001 - shown to the member
            ui.notify(f"Could not change your presence: {e}", type="warning")
            return
        self.show_mode()

    def silence(self, hours: int | None) -> None:
        self.rt.notifications_silenced_until = time.time() + hours * 3600 if hours else None
        self.show_mode()

    async def sign_out(self) -> None:
        if self.rt.session is not None:
            await io(self.rt.session.sign_out)
        ui.navigate.to(SIGNED_OUT)


MODE_DOT = {"online": "bg-green-6", "focused": "bg-amber-7", "hidden": "bg-grey-6"}
PRESENCE_MODES = (
    ("online", "Online", "others see you online"),
    ("focused", "Focused", "busy: others see you in amber"),
    ("hidden", "Hidden", "others see you offline"),
)
MODE_HOURS = (1, 4, 8)


def _clock(ts: float | None) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M") if ts else ""


def sync_avatar(session: Any, profile: Profile) -> str | None:
    """The member's picture from the ``avatar`` module (V3-D81), set first from the OIDC profile
    when it changed. An org without the module gives the OIDC picture."""
    if profile.member is None:
        return profile.picture
    try:
        rows = session.query(avatar.avatars, avatar.AvatarsParams(members=[profile.member]))
        current = rows[0].picture if rows else None
        if profile.picture and profile.picture != current:
            session.command(avatar.set_picture, avatar.SetPicture(picture=profile.picture))
            current = profile.picture
        return current
    except Exception:  # noqa: BLE001 - the header still shows something
        log.info("avatar: the org's avatar module did not answer", exc_info=True)
        return profile.picture


__all__ = ["ShellView", "build_ui", "create_app", "load_theme_manager", "prepare", "sync_avatar"]
