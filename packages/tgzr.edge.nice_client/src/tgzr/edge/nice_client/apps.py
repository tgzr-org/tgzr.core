"""``NiceApp``: what an app plugin declares (pages, header items, widgets...).

An app is one module-level instance configured by its arguments, with
decorators registering handlers, like a FastAPI app::

    from tgzr.edge.nice_client.apps import NiceApp
    from tgzr.edge.nice_client.plugins import AppPlugin

    app = NiceApp("acme", title="Acme", description="Acme tools")

    @app.setup                      # at load, before the client is ready (sync)
    def _() -> None:
        (app.context.home.org.etc / "acme.toml").touch()

    @app.page("/", title="Acme")    # /apps/acme
    async def index() -> None:
        ui.label("Hello")
        app.render_widget("widget:other:summary", limit=3)

    @app.widget("summary")          # widget:acme:summary, for other apps
    def summary(limit: int = 5) -> None: ...

    class AcmePlugin(AppPlugin):
        def get_app(self) -> NiceApp:
            return app

and the entry point ``acme = "acme_app:AcmePlugin"`` in the group
``tgzr.edge.nice_client.plugins``.

Handlers:

* ``@setup``: once at load, before the client reports ready. Sync only.
  An exception refuses the app (listed on ``/plugins``).
* ``@startup``: once per process, when the client is ready. Sync or async.
* ``@connect``: each time a UI (a window or a tab) connects. Sync or async.
* ``@page(path, title=None)``: a sub-page at ``/apps/<name><path>``; path
  parameters (``/items/{item_id}``) are passed as NiceGUI does. A page with a
  ``title`` and no parameter gets a link in the drawer. Sync or async.
* ``@header``: rendered in the header on every page, whichever app is shown;
  called with the shown app (every page belongs to an app: the client's own
  pages to the builtin ``manage`` app) and the page path
  (``/apps/acme/items/42``, no query). Sync or async::

      @app.header
      def _(shown: NiceApp | None, path: str) -> None:
          if shown is app:
              ui.label("Acme")
* ``@header_menu``: rendered in the header's ⋮ menu while one of the app's
  pages is shown. Sync or async.
* ``@right_panel``: the app's tab in the right drawer (vertical tabs, one per
  app with a right panel). Called on every page with the tab
  (a ``ui.tab``: add a badge, change its label, select it), the shown app and
  the page path, inside the tab's panel. The panel and the tab's children are
  cleared before each call. Sync or async::

      @app.right_panel
      def _(tab: ui.tab, shown: NiceApp, path: str) -> None:
          with tab:
              ui.badge("3").props("floating")
          ui.label("Acme tools")
* ``@widget(name, title=, icon=, description=, size=, min_size=,
  max_size=, options=)``: a renderer other apps embed with
  ``render_widget("widget:<app>:<name>", **kwargs)``. Sync only. Its
  metadata (:class:`WidgetInfo`) lets a host (a home screen) list, size and
  configure it: sizes are ``(columns, rows)`` of a grid, and ``options`` a
  pydantic model whose fields all have defaults; a widget with options is
  called with one argument, the validated model::

      class SummaryOptions(BaseModel):
          limit: int = 5

      @app.widget("summary", title="Summary", size=(2, 1), options=SummaryOptions)
      def _(options: SummaryOptions) -> None: ...

* ``@on_context_change`` (client API 3): called with the new context
  (:class:`~tgzr.edge.nice_client.context.EntityRef` or None) when the user
  picks another one in the shell's context picker. Sync or async.
* ``@on_org_events(*stream_types, debounce=0.3)`` (V3-D45): called with the
  org's new events of those stream types (``messages.Delivery``), the ones
  received within ``debounce`` seconds together, as the user may read them.
  One SSE connection per client serves every app. Sync or async.

Handlers take no context argument: they read :attr:`NiceApp.context`
(``app.context.entity``, ``.session``, ``.agent``, ``.host``...).

User documents (:mod:`tgzr.edge.nice_client.user_documents`): what the app
keeps for its user (settings, a layout...), as named pydantic models stored in
the app's folder and synced by the org to the user's other machines::

    class Prefs(BaseModel):
        sort: str = "date"

    prefs = app.document("prefs", Prefs)

    value = prefs.load()        # the defaults until something is saved
    prefs.save(value)
    prefs.delete()              # back to the defaults

Services (:mod:`tgzr.edge.nice_client.services`, D65): typed services between
apps, ``app.provide(Contract, Implementation, priority=...)`` and
``ref = app.require(Contract)`` then ``ref.get()``.

Shell layout: the client's shell shows a header, a left drawer (the shown
app's titled pages) and a right drawer (the right panels), each shown or
hidden by a floating toggle icon. ``layout=ShellLayout(...)`` gives the app's
defaults: whether each one is open when the app is first shown, and whether
its toggle icon is visible. The user's changes are kept per app while the
client runs. ``app.context.shell.set_launcher_app(name)`` (in ``@setup`` or
``@startup``) makes that app's main page the client's ``/``.
``app.context.set_presenting(True)`` (in a page handler) hides the window's
header, drawers and toggles until ``set_presenting(False)`` or another app is
shown, without changing the user's panel states.
"""

from __future__ import annotations

import fnmatch
import inspect
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

from pydantic import BaseModel, ValidationError
from tgzr.edge.nice_client.actions import Action, ActionContextInfo, make_action
from tgzr.edge.nice_client.live import LiveHandler
from tgzr.edge.nice_client.services import (
    Provision,
    Service,
    ServicePriority,
    ServiceRef,
    check_contract,
    check_provision,
)
from tgzr.edge.nice_client.user_documents import DocumentStore, UserDocument
from tgzr.libs.package_management.org_modules import parse_module_spec, unmet_modules

if TYPE_CHECKING:
    from tgzr.edge.nice_client.agent import ClientAgent
    from tgzr.edge.nice_client.app_manager import NiceAppManager
    from tgzr.edge.nice_client.context import EntityRef
    from tgzr.edge.nice_client.host import Host
    from tgzr.edge.nice_client.live import LiveClient
    from tgzr.edge.nice_client.runtime import ClientRuntime
    from tgzr.edge.nice_client.session import ClientSession
    from tgzr.edge.nice_client.shell import Shell

__all__ = [
    "OrgEventHandler",
    "AppContext",
    "AppNotLoaded",
    "InvalidWidgetId",
    "NiceApp",
    "PageInfo",
    "Panel",
    "ShellLayout",
    "WidgetInfo",
    "WidgetNotFound",
    "WidgetOptionsInvalid",
    "parse_widget_id",
]

F = TypeVar("F", bound=Callable[..., Any])
M = TypeVar("M", bound=BaseModel)
S = TypeVar("S", bound=Service)

_NAME = re.compile(r"^[a-z][a-z0-9_-]*$")
_PARAM = re.compile(r"\{[^}]*\}")
WIDGET_PREFIX = "widget"


class AppNotLoaded(RuntimeError):
    """The app's context is read before the client loaded it."""


class WidgetNotFound(LookupError):
    pass


class InvalidWidgetId(ValueError):
    pass


class WidgetOptionsInvalid(ValueError):
    """The options given to a widget do not validate against its options model."""


Size = tuple[int, int]  # (columns, rows)


@dataclass(frozen=True)
class WidgetInfo:
    """A widget an app declares with ``@app.widget``: its renderer and what a
    host needs to list, size and configure it."""

    name: str
    fn: Callable[..., Any]
    title: str
    description: str = ""
    icon: str = "widgets"
    size: Size = (1, 1)  # the default span, in (columns, rows)
    min_size: Size = (1, 1)
    max_size: Size | None = None  # None: no maximum
    options: type[BaseModel] | None = None  # every field has a default
    # Offered for an item (client API 3.3): in the action contexts ``offered_in`` (patterns, as an
    # action's ``contexts``) whose item is an ``item``, with ``options_for(item)`` as its options.
    # A host (the home screen's Add to Home Screen) finds it with ``manager.widget_offers``.
    item: type | None = None
    offered_in: tuple[str, ...] = ()
    options_for: Callable[[Any], BaseModel] | None = None

    def offered(self, context: str, item: Any) -> bool:
        """Whether this widget is offered in action context ``context`` (its full name) for ``item``."""
        return (
            self.item is not None
            and isinstance(item, self.item)
            and any(fnmatch.fnmatchcase(context, p) for p in self.offered_in)
        )

    def options_of(self, item: Any) -> dict[str, Any]:
        """The options for ``item`` (JSON), as a placement stores them."""
        assert self.options_for is not None
        return self.options_for(item).model_dump(mode="json")

    def render(self, widget_id: str, **kwargs: Any) -> Any:
        """Build the widget here: ``fn(Options(**kwargs))`` with an options
        model, ``fn(**kwargs)`` without one."""
        if self.options is None:
            return self.fn(**kwargs)
        try:
            value = self.options.model_validate(kwargs)
        except ValidationError as e:
            raise WidgetOptionsInvalid(f"{widget_id}: invalid options: {e}") from e
        return self.fn(value)


def _check_size(app: str, widget: str, label: str, size: Size) -> None:
    if len(size) != 2 or any(not isinstance(v, int) or v < 1 for v in size):
        raise ValueError(f"app {app!r}: widget {widget!r}: {label} must be (columns, rows) >= 1, got {size!r}")


def parse_widget_id(widget_id: str) -> tuple[str, str]:
    """``"widget:<app>:<name>"`` -> ``(app, name)``."""
    parts = widget_id.split(":")
    if len(parts) != 3 or parts[0] != WIDGET_PREFIX or not _NAME.match(parts[1]) or not parts[2]:
        raise InvalidWidgetId(f"invalid widget id {widget_id!r}: expected 'widget:<app-name>:<widget-name>'")
    return parts[1], parts[2]


@dataclass(frozen=True)
class Panel:
    """One part of the shell (header, left or right drawer), as an app wants it."""

    open: bool = True  # when the app is first shown
    toggle: bool = True  # the floating icon that shows or hides it is visible


@dataclass(frozen=True)
class ShellLayout:
    header: Panel = Panel()
    left_drawer: Panel = Panel()
    right_drawer: Panel = Panel(open=False)


class AppContext:
    """What an app's handlers reach through :attr:`NiceApp.context` (client API 3).

    * ``entity``: the context the user picked (:class:`~.context.EntityRef`), or None;
    * ``session``: the org (:class:`~.session.ClientSession`, an ``OrgSession``);
    * ``agent``: the local agent (:class:`~.agent.ClientAgent`), None outside TGZR;
    * ``host``: the Host service (:class:`~.host.Host`): notifications, pickers, links;
    * ``home``: the tgzr home folder (None in tests), ``org_url``, ``shell``, ``manager``;
    * ``runtime``: the whole client (:class:`~.runtime.ClientRuntime`).
    """

    def __init__(self, runtime: ClientRuntime, manager: NiceAppManager, shell: Shell, nicegui_app: Any = None) -> None:
        self.runtime = runtime
        self.manager = manager
        self.shell = shell
        self.nicegui_app = nicegui_app

    @property
    def org_url(self) -> str:
        return self.runtime.org_url

    @property
    def home(self) -> Path | None:
        return self.runtime.home

    @property
    def session(self) -> ClientSession | None:
        return self.runtime.session

    @property
    def agent(self) -> ClientAgent | None:
        return self.runtime.agent

    @property
    def entity(self) -> EntityRef | None:
        return self.runtime.context.entity

    def settings(self, ref: Any) -> Any:
        """A settings key's effective values for the current context (the org root's
        without one), as the key's model (V3-D49). Cached per (entity, key) until the
        org's settings change. Blocking on a cache miss: call it from ``io_bound`` in
        async handlers; follow changes with ``@app.on_org_events("settings.Value")``."""
        if self.session is None:
            raise RuntimeError("no org session: settings need a signed-in client")
        entity = self.entity
        key = (entity.id if entity is not None else None, ref.name)
        cache = self.runtime.settings_cache
        if key not in cache:
            cache[key] = dict(self.session.settings_explain(ref, key[0]).values)
        return ref.validate(cache[key])

    def set_entity(self, entity: EntityRef | None) -> None:
        """Change the user's context (the picker does this; apps may too)."""
        self.runtime.context.set(entity)

    @property
    def live(self) -> LiveClient:
        """The live channel (V3-D77, client API 3.6): ``watch``, ``unwatch``, ``publish``, ``online``."""
        if self.runtime.live is None:
            raise RuntimeError("no live channel: it needs a signed-in client with its UI prepared")
        return self.runtime.live

    @property
    def host(self) -> Host:
        from tgzr.edge.nice_client.host import Host

        return self.manager.service(Host)

    def set_presenting(self, on: bool) -> None:
        """In a page handler: hide (True) or show again (False) this window's header,
        drawers and their toggle icons, for a slide show or a full-page view. The
        user's panel states are not changed; showing another app ends it."""
        view = self.runtime.view()
        if view is not None:
            view.set_presenting(on)


@dataclass(frozen=True)
class OrgEventHandler:
    """An app's subscription to org events (``@app.on_org_events``)."""

    stream_types: tuple[str, ...]
    fn: Callable[[list[Any]], Any]
    debounce: float = 0.3


@dataclass(frozen=True)
class PageInfo:
    path: str  # relative to the app: "/", "/items/{item_id}"
    handler: Callable[..., Any]
    title: str | None = None

    @property
    def has_params(self) -> bool:
        return bool(_PARAM.search(self.path))


def _no_async(decorator: str, fn: Callable[..., Any]) -> None:
    if inspect.iscoroutinefunction(fn):
        raise TypeError(f"@{decorator} takes a sync function, {fn.__qualname__} is async")


class NiceApp:
    def __init__(
        self,
        name: str,
        *,
        title: str | None = None,
        description: str = "",
        icon: str = "extension",
        client_api: str = ">=3,<4",
        layout: ShellLayout | None = None,
    ) -> None:
        if not _NAME.match(name):
            raise ValueError(
                f"invalid app name {name!r}: lowercase letters, digits, '_' or '-', starting with a letter"
            )
        self.name = name
        self.title = title or name
        self.description = description
        self.icon = icon
        self.client_api = client_api
        self.layout = layout if layout is not None else ShellLayout()
        self.setup_handlers: list[Callable[[], Any]] = []
        self.startup_handlers: list[Callable[[], Any]] = []
        self.connect_handlers: list[Callable[[], Any]] = []
        self.header_handlers: list[Callable[[NiceApp | None, str], Any]] = []
        self.header_menu_handlers: list[Callable[[], Any]] = []
        self.right_panel_handlers: list[Callable[[Any, NiceApp, str], Any]] = []
        self.context_handlers: list[Callable[[Any], Any]] = []
        self.org_event_handlers: list[OrgEventHandler] = []
        self.live_handlers: list[LiveHandler] = []
        self.pages: dict[str, PageInfo] = {}
        self.widgets: dict[str, WidgetInfo] = {}
        self.documents: dict[str, UserDocument[Any]] = {}
        self.provisions: list[Provision] = []
        self.requirements: list[type[Service]] = []
        # Actions (V3-D58): the contexts this app offers, and the actions it contributes.
        self.action_contexts: dict[str, ActionContextInfo] = {}
        self.actions: dict[str, Action] = {}
        self._context: AppContext | None = None

    def __repr__(self) -> str:
        return f"NiceApp({self.name!r})"

    # -- context ----------------------------------------------------------

    @property
    def context(self) -> AppContext:
        if self._context is None:
            raise AppNotLoaded(f"app {self.name!r} is not loaded by a client yet")
        return self._context

    def bind(self, context: AppContext | None) -> None:
        """Set by the client's app manager."""
        self._context = context

    # -- decorators -------------------------------------------------------

    def setup(self, fn: F) -> F:
        _no_async("setup", fn)
        self.setup_handlers.append(fn)
        return fn

    def startup(self, fn: F) -> F:
        self.startup_handlers.append(fn)
        return fn

    def connect(self, fn: F) -> F:
        self.connect_handlers.append(fn)
        return fn

    def header(self, fn: F) -> F:
        self.header_handlers.append(fn)
        return fn

    def header_menu(self, fn: F) -> F:
        self.header_menu_handlers.append(fn)
        return fn

    def right_panel(self, fn: F) -> F:
        self.right_panel_handlers.append(fn)
        return fn

    # -- org modules (V3-D40) --------------------------------------------------------------

    async def missing_modules(self, specs: Iterable[str]) -> list[str]:
        """The module specs (``"tasks>=1.0,<2"``: a module namespace and module versions)
        the org does not meet, in words (``"tasks (not installed)"``); empty when it
        meets them all. Raises ValueError on an invalid spec, and the session's
        exceptions (not signed in, org unavailable); :meth:`modules_available` shows
        those in the page."""
        from tgzr.edge.nice_client.runtime import io

        specs = list(specs)
        for spec in specs:
            parse_module_spec(spec)  # a developer error: raised before any call
        return unmet_modules(specs, await io(self.context.runtime.read_org_modules))

    async def modules_available(self, specs: Iterable[str]) -> bool:
        """Guard a page that needs org modules: True when the org has them; else a
        message in the page names what is missing, and False::

            @app.page("/board")
            async def board() -> None:
                if not await app.modules_available(["tasks>=1.0"]):
                    return
                ...

        Every app loads whatever the org has: only its pages that need a module check it."""
        from nicegui import ui

        specs = list(specs)
        for spec in specs:
            parse_module_spec(spec)
        rt = self.context.runtime
        ok, modules = await rt.fetch(rt.read_org_modules)
        if not ok:
            return False
        missing = unmet_modules(specs, modules)
        if not missing:
            return True
        with ui.row().classes("items-center gap-2 no-wrap").mark("modules-missing"):
            ui.icon("extension_off").classes("text-2xl text-warning")
            ui.label(
                f"This page needs {'a module' if len(missing) == 1 else 'modules'} this org does not have: "
                f"{', '.join(missing)}. Ask an org admin to install "
                f"{'it' if len(missing) == 1 else 'them'}."
            )
        return False

    def on_context_change(self, fn: F) -> F:
        """Called (sync or async) with the new :class:`~.context.EntityRef` (or
        None) when the user picks another context. Runs in the client's event
        loop, outside any page: update state, and let pages follow."""
        self.context_handlers.append(fn)
        return fn

    def on_org_events(self, *stream_types: str, debounce: float = 0.3) -> Callable[[F], F]:
        """Follow the org's events of ``stream_types`` (V3-D45). The handler (sync or async)
        gets a list of :class:`~tgzr.orgs.contract.StoredEvent`, those received within
        ``debounce`` seconds, in the client's event loop, outside any page: refresh state,
        and let pages follow. Only events the user may read arrive (the org filters them)."""
        if not stream_types:
            raise ValueError(f"app {self.name!r}: on_org_events needs at least one stream type")

        def decorate(fn: F) -> F:
            self.org_event_handlers.append(OrgEventHandler(tuple(stream_types), fn, debounce))
            return fn

        return decorate

    def on_live(self, topic: str) -> Callable[[F], F]:
        """Follow a live topic (V3-D77, client API 3.6): the handler (sync or async) gets each
        signal ``{"topic", "object", "sender", "data", "ts"}`` in the client's event loop, for
        the objects watched with ``app.context.live.watch(topic, object)``. ``org.presence``
        needs no watch. Signals are never stored: a client that was not connected missed them."""
        if not topic or "@" in topic:
            raise ValueError(f"app {self.name!r}: on_live needs a topic like 'talky.typing', got {topic!r}")

        def decorate(fn: F) -> F:
            self.live_handlers.append(LiveHandler(topic, fn))
            return fn

        return decorate

    # -- shell (client API 3.6) ------------------------------------------------------------

    def show_right_panel(self) -> bool:
        """Open the right drawer on this app's tab, in the window running the caller (an action,
        a page handler). False when there is no such window or panel. Client API 3.6."""
        view = self.context.runtime.view()
        return bool(view is not None and view.show_right_panel(self.name))

    async def require_agreement(self, name: str) -> bool:
        """Make sure the signed-in member agreed to the current version of the terms ``name``
        (V3-D78, client API 3.6): when not, show the terms in a dialog. True once agreed, False
        when the member declined. Call it before a command that requires the agreement."""
        from tgzr.edge.nice_client.terms import require_agreement

        return await require_agreement(self.context, name)

    def page(self, path: str = "/", *, title: str | None = None) -> Callable[[F], F]:
        if not path.startswith("/"):
            raise ValueError(f"app {self.name!r}: page path {path!r} must start with '/'")
        if path != "/":
            path = path.rstrip("/")
        if path in self.pages:
            raise ValueError(f"app {self.name!r}: page {path!r} is already declared")

        def register(fn: F) -> F:
            self.pages[path] = PageInfo(path, fn, title)
            return fn

        return register

    def widget(
        self,
        name: str,
        *,
        title: str | None = None,
        description: str = "",
        icon: str = "widgets",
        size: Size = (1, 1),
        min_size: Size = (1, 1),
        max_size: Size | None = None,
        options: type[BaseModel] | None = None,
        item: type | None = None,
        offered_in: Sequence[str] = (),
        options_for: Callable[[Any], BaseModel] | None = None,
    ) -> Callable[[F], F]:
        """Declare a widget. ``item``, ``offered_in`` and ``options_for`` (client API 3.3) offer
        it for items of type ``item`` in those action contexts: a host such as the home screen
        adds it with ``options_for(item)``. All three go together, with an ``options`` model."""
        if not name or ":" in name:
            raise ValueError(f"app {self.name!r}: invalid widget name {name!r}")
        if name in self.widgets:
            raise ValueError(f"app {self.name!r}: widget {name!r} is already declared")
        _check_size(self.name, name, "size", size)
        _check_size(self.name, name, "min_size", min_size)
        if max_size is not None:
            _check_size(self.name, name, "max_size", max_size)
        upper = max_size or size
        if not (min_size[0] <= size[0] <= upper[0] and min_size[1] <= size[1] <= upper[1]):
            raise ValueError(
                f"app {self.name!r}: widget {name!r}: expected min_size <= size <= max_size, "
                f"got {min_size} <= {size} <= {max_size}"
            )
        if options is not None:
            required = [f for f, info in options.model_fields.items() if info.is_required()]
            if required:
                raise ValueError(
                    f"app {self.name!r}: widget {name!r}: every option needs a default ({options.__name__}: {required})"
                )

        offered = (item is not None, bool(offered_in), options_for is not None)
        if any(offered) and not all(offered):
            raise ValueError(f"app {self.name!r}: widget {name!r}: give item, offered_in and options_for together")
        if all(offered) and options is None:
            raise ValueError(f"app {self.name!r}: widget {name!r}: an offered widget needs an options model")
        if isinstance(offered_in, str):
            offered_in = (offered_in,)

        def register(fn: F) -> F:
            _no_async("widget", fn)
            self.widgets[name] = WidgetInfo(
                name,
                fn,
                title or name,
                description,
                icon,
                (size[0], size[1]),
                (min_size[0], min_size[1]),
                (max_size[0], max_size[1]) if max_size else None,
                options,
                item,
                tuple(offered_in),
                options_for,
            )
            return fn

        return register

    # -- actions (V3-D58) -------------------------------------------------

    def action_context(
        self,
        name: str,
        *,
        kind: str = "toolbar",
        item: type | None = None,
        selection: str = "none",
        title: str = "",
        description: str = "",
    ) -> ActionContextInfo:
        """Declare a place in this app's pages where actions render (``<app>.<name>``): part of
        the app's public API. Place it with ``ActionBar``, ``ActionMenu`` or ``ActionSlot``
        (``tgzr.edge.nice_client.actions``); ``kind``: "menu", "toolbar" or "widget"."""
        if name in self.action_contexts:
            raise ValueError(f"app {self.name!r}: action context {name!r} is already declared")
        info = ActionContextInfo(self.name, name, kind, item, selection, title, description)
        self.action_contexts[name] = info
        return info

    def action(self, id: str, *, title: str, **meta: Any) -> Callable[[F], F]:
        """Contribute an action (``<app>.<id>``) to other apps' contexts; the arguments are
        those of :func:`tgzr.edge.nice_client.actions.action`. Returns the function."""
        if id in self.actions:
            raise ValueError(f"app {self.name!r}: action {id!r} is already declared")

        def register(fn: F) -> F:
            self.actions[id] = make_action(id, fn, title=title, **meta)
            return fn

        return register

    # -- user documents ---------------------------------------------------

    def document(self, name: str, model: type[M]) -> UserDocument[M]:
        """The app's user document ``name``, read and written as ``model`` (a
        pydantic model whose fields all have defaults: they are the document
        until something is saved). Declare it once, at module level; it is
        usable once the app is loaded."""
        if not _NAME.match(name):
            raise ValueError(
                f"app {self.name!r}: invalid document name {name!r}: lowercase letters, digits, "
                "'_' or '-', starting with a letter"
            )
        existing = self.documents.get(name)
        if existing is not None:
            if existing.model is not model:
                raise ValueError(
                    f"app {self.name!r}: document {name!r} is already declared as {existing.model.__name__}"
                )
            return existing
        document = UserDocument(self.name, name, model, self._document_store)
        self.documents[name] = document
        return document

    def _document_store(self) -> DocumentStore:
        return self.context.manager.documents

    # -- services (D65) ---------------------------------------------------

    def provide(
        self, contract: type[S], implementation: type[S], *, priority: ServicePriority = ServicePriority.PROD
    ) -> None:
        """Offer ``implementation`` (built once, with this app) for ``contract``
        (see :mod:`tgzr.edge.nice_client.services`). The base app that defines
        the contract gives its own implementation ``ServicePriority.DEFAULT``."""
        check_provision(f"app {self.name!r}", contract, implementation)
        if any(p.contract is contract for p in self.provisions):
            raise ValueError(f"app {self.name!r}: the service {contract.__qualname__} is already provided")
        self.provisions.append(Provision(self.name, contract, implementation, ServicePriority(priority)))

    def require(self, contract: type[S]) -> ServiceRef[S]:
        """Declare that this app uses ``contract``; the client refuses the app
        when no app provides it, and sets the provider up first. Call it at
        module level; ``.get()`` on the result gives the implementation."""
        check_contract(f"app {self.name!r}", contract)
        if contract not in self.requirements:
            self.requirements.append(contract)
        return ServiceRef(self, contract, lambda c: self.context.manager.service(c))

    # -- helpers ----------------------------------------------------------

    def nav_pages(self) -> list[PageInfo]:
        """The pages listed in the left drawer: titled, without path parameters."""
        return [p for p in self.pages.values() if p.title and not p.has_params]

    def widget_id(self, name: str) -> str:
        return f"{WIDGET_PREFIX}:{self.name}:{name}"

    def url(self, path: str = "/") -> str:
        """The client URL of one of this app's pages (``path`` relative to the app)."""
        return f"/apps/{self.name}" + ("" if path == "/" else path)

    def render_widget(self, widget_id: str, **kwargs: Any) -> Any:
        """Render another app's (or this app's) widget here; raises
        :class:`WidgetNotFound`, or :class:`WidgetOptionsInvalid` when the widget
        has an options model that ``kwargs`` do not validate against."""
        return self.context.manager.render_widget(widget_id, **kwargs)

    def has_widget(self, widget_id: str) -> bool:
        return self.context.manager.has_widget(widget_id)

    def widget_info(self, widget_id: str) -> WidgetInfo:
        """Another app's (or this app's) widget metadata; raises :class:`WidgetNotFound`."""
        return self.context.manager.widget_info(widget_id)

    def widget_offers(self, context: str, item: Any) -> list[tuple[str, WidgetInfo]]:
        """The widgets (ids and metadata) offered in action context ``context`` for ``item``
        (client API 3.3)."""
        return self.context.manager.widget_offers(context, item)
