"""The client side of app plugins: binds each loaded :class:`NiceApp` to the
client and calls its handlers when appropriate.

* :meth:`NiceAppManager.setup`: at start, before the client reports ready;
  an app whose ``@setup`` fails is refused.
* :meth:`NiceAppManager.startup`: once, when the client is ready.
* :meth:`NiceAppManager.connect`: each time a UI connects (the root page).
* :meth:`NiceAppManager.routes`: the apps' sub-pages, ``/apps/<name><path>``.
* :meth:`NiceAppManager.render_header`: every app's, on every page, with the
  shown app and the page path.
* :meth:`NiceAppManager.render_header_menu`: the shown app's.
* :meth:`NiceAppManager.render_right_panel`: one app's tab in the right drawer.

The client's builtin apps (:data:`BUILTIN_APPS`: ``apps``, the default
launcher, and ``manage``, the client's own pages) come first, loaded like
plugins. The manager owns the process-wide :class:`~tgzr.edge.nice_client.shell.Shell`.
* :meth:`NiceAppManager.render_widget`: ``widget:<app>:<name>``, for any app.
* :meth:`NiceAppManager.service`: the implementation bound to a service
  contract (D65, :mod:`tgzr.edge.nice_client.services`). ``setup`` first binds
  every contract and refuses the apps whose services cannot be given; the
  handlers then run with providers before their consumers.
"""

from __future__ import annotations

import functools
import inspect
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, TypeVar

from tgzr.edge.nice_client._version import __version__
from tgzr.edge.nice_client.actions import ActionPackage, ActionRegistry
from tgzr.edge.nice_client.apps import AppContext, NiceApp, WidgetInfo, WidgetNotFound, parse_widget_id
from tgzr.edge.nice_client.plugins import BUILTIN_APP_NAMES, LoadedPlugin, PluginReport
from tgzr.edge.nice_client.services import (
    PackageProvider,
    Resolution,
    Service,
    ServicePackage,
    ServiceRegistry,
    load_service_packages,
)
from tgzr.edge.nice_client.shell import Shell
from tgzr.edge.nice_client.user_documents import DocumentStore
from tgzr.libs.services import PackageContext

if TYPE_CHECKING:
    from tgzr.edge.nice_client.context import EntityRef
    from tgzr.edge.nice_client.runtime import ClientRuntime

log = logging.getLogger("tgzr.edge.nice_client.apps")

# The manager of this client process (one per process; the latest set up in tests): the action
# elements find the actions through it (V3-D58).
CURRENT: NiceAppManager | None = None

# Called before a page is built, with the page's app; False: do not build it.
EnterPage = Callable[[NiceApp], Awaitable[bool]]
S = TypeVar("S", bound=Service)


async def call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Call a sync or async handler."""
    result = fn(*args, **kwargs)
    if inspect.isawaitable(result):
        result = await result
    return result


def wrap_page(handler: Callable[..., Any], app: NiceApp, enter: EnterPage) -> Callable[..., Any]:
    """A sub-page builder that runs ``enter(app)`` first (and stops if it
    returns False). It keeps the
    handler's signature (``__wrapped__``), so NiceGUI still passes path parameters."""

    @functools.wraps(handler)
    async def page(*args: Any, **kwargs: Any) -> None:
        if await enter(app):
            await call(handler, *args, **kwargs)

    return page


class NiceAppManager:
    def __init__(
        self,
        report: PluginReport | None = None,
        *,
        services: Mapping[type[Service], Service] | None = None,
        packages: Sequence[ServicePackage] | None = None,
        action_packages: Sequence[ActionPackage] | None = None,
    ) -> None:
        """``services``: implementations given for contracts instead of any
        provider's (tests: a fake service). ``packages``: the service packages
        to bind (default: those of the ``tgzr.edge.services`` entry point group,
        loaded at setup)."""
        self.report = report if report is not None else PluginReport()
        self.report.loaded[:0] = builtin_apps()
        self.shell = Shell(self)
        # The apps' user documents (D62): in memory until setup() gives a home.
        self.documents = DocumentStore()
        self._started = False
        # Services (D65, V3-D48): the apps and the service packages, one resolution.
        self.services = ServiceRegistry(services, kind="app")
        self._packages_given = None if packages is None else list(packages)
        self.package_providers: dict[str, PackageProvider] = {}  # bound or not refused yet
        self.refused_packages: dict[str, str] = {}  # name -> reason
        self._packages_loaded = False
        self.runtime: ClientRuntime | None = None
        # Actions (V3-D58): the apps' and the action packages' (``tgzr.edge.actions``, or given).
        self.actions = ActionRegistry(self)
        self._action_packages_given = None if action_packages is None else list(action_packages)

    @property
    def resolution(self) -> Resolution:
        return self.services.resolution

    @property
    def apps(self) -> list[NiceApp]:
        return [p.app for p in self.report.loaded]

    def with_main_page(self) -> list[NiceApp]:
        """The apps with a ``/`` page (``/apps/<name>``): the launcher and the app switcher list only these."""
        return [a for a in self.apps if "/" in a.pages]

    def get_app(self, name: str) -> NiceApp:
        for app in self.apps:
            if app.name == name:
                return app
        raise LookupError(f"no app {name!r} (loaded: {[a.name for a in self.apps]})")

    # -- lifecycle --------------------------------------------------------

    def setup(
        self, runtime: ClientRuntime | None = None, *, org_url: str = "https://org.test", nicegui_app: Any = None
    ) -> ClientRuntime:
        """Bind the services, refuse the apps whose services cannot be given,
        then bind every app to the client and run its ``@setup`` handlers,
        providers first. An app whose setup fails is refused, and the services
        are bound again without it. Without ``runtime``, a bare one for
        ``org_url`` (no session, no agent: tests). Returns the runtime."""
        if runtime is None:
            from tgzr.edge.nice_client.runtime import ClientRuntime

            runtime = ClientRuntime(org_url=org_url)
        global CURRENT
        CURRENT = self
        self.runtime = runtime
        runtime.apps = self
        apps_dir = runtime.apps_dir()
        if apps_dir is not None:
            self.documents.open(apps_dir)
        if self._context_listener not in runtime.context.listeners:
            runtime.context.listeners.append(self._context_listener)
        self._load_packages(runtime)
        while True:
            self._resolve()
            name = self.services.next_to_set_up()
            if name is None:
                return runtime
            loaded = self._loaded(name)
            app = loaded.app
            app.bind(AppContext(runtime, self, self.shell, nicegui_app))
            self.services.set_ready(name)
            try:
                for handler in app.setup_handlers:
                    handler()
            except Exception as e:  # noqa: BLE001
                log.exception("app %s: setup failed", app.name)
                app.bind(None)
                self.services.set_ready(name, False)
                self.report.refuse(loaded, f"setup failed: {type(e).__name__}: {e}")

    def _load_packages(self, runtime: ClientRuntime) -> None:
        """The service packages (V3-D48), once: ready from the start, with a
        context giving only the session and the current entity."""
        if self._packages_loaded:
            return
        self._packages_loaded = True
        self.actions.load_packages(given=self._action_packages_given)
        if self._packages_given is None:
            found = load_service_packages(runtime="client")
            packages = found.packages
            self.refused_packages.update(found.refused)
        else:
            packages = [p for p in self._packages_given if p.applies_to("client")]
        apps = {a.name for a in self.apps}
        context = PackageContext(lambda: runtime.session, lambda: runtime.context.entity)
        for package in packages:
            if package.name in apps:
                self._refuse_package(package.name, f"the name {package.name!r} is an app's")
                continue
            try:
                package.provisions()
            except (TypeError, ValueError) as e:
                self._refuse_package(package.name, str(e))
                continue
            self.package_providers[package.name] = PackageProvider(package, context)
            self.services.set_ready(package.name)

    def _refuse_package(self, name: str, reason: str) -> None:
        log.error("service package %s refused: %s", name, reason)
        self.refused_packages[name] = reason
        self.package_providers.pop(name, None)

    def _context_listener(self, entity: EntityRef | None) -> None:
        """The context changed: the apps' ``@on_context_change`` handlers, in the event loop."""
        import asyncio

        coro = self.context_changed(entity)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None:
            loop.create_task(coro)
            return
        from nicegui import core

        if core.loop is not None and core.loop.is_running():
            asyncio.run_coroutine_threadsafe(coro, core.loop)
        else:
            asyncio.run(coro)

    async def context_changed(self, entity: EntityRef | None) -> None:
        """Call every app's ``@on_context_change`` handlers with ``entity``."""
        for app in self.ordered_apps():
            for handler in app.context_handlers:
                try:
                    await call(handler, entity)
                except Exception:  # noqa: BLE001
                    log.exception("app %s: on_context_change handler %s failed", app.name, handler.__qualname__)

    def _loaded(self, name: str) -> LoadedPlugin:
        return next(p for p in self.report.loaded if p.app.name == name)

    def _resolve(self) -> None:
        """Bind the contracts among the service packages and the loaded apps;
        refuse those that cannot work."""
        apps = self.apps
        packages = list(self.package_providers.values())
        providers: dict[str, Any] = {p.name: p for p in packages} | {a.name: a for a in apps}
        provisions = [v for p in packages for v in p.package.provisions()] + [v for a in apps for v in a.provisions]
        requirements = {p.name: list(p.package.requires) for p in packages} | {a.name: a.requirements for a in apps}
        self.services.resolve(providers, provisions, requirements)
        for name, reason in self.resolution.refused.items():
            if name in self.package_providers:
                self._refuse_package(name, reason)
                continue
            log.error("app %s refused: %s", name, reason)
            self.report.refuse(self._loaded(name), reason)

    def ordered_apps(self) -> list[NiceApp]:
        """The apps in handler order: providers before their consumers."""
        rank = {n: i for i, n in enumerate(self.resolution.order)}
        return sorted(self.apps, key=lambda a: rank.get(a.name, len(rank)))

    def service(self, contract: type[S]) -> S:
        """The implementation bound to ``contract``, built once with its
        provider; raises :class:`ServiceMissing`, :class:`ServiceConflict`
        or :class:`ServiceNotReady` (the provider is not set up yet)."""
        return self.services.get(contract)

    async def startup(self) -> None:
        """The apps' ``@startup`` handlers, once per process."""
        if self._started:
            return
        self._started = True
        await self._run_all("startup", lambda a: a.startup_handlers)

    async def connect(self) -> None:
        """The apps' ``@connect`` handlers, for the UI connecting now."""
        await self._run_all("connect", lambda a: a.connect_handlers)

    async def _run_all(self, what: str, handlers: Callable[[NiceApp], list[Callable[[], Any]]]) -> None:
        for app in self.ordered_apps():
            for handler in handlers(app):
                try:
                    await call(handler)
                except Exception:  # noqa: BLE001
                    log.exception("app %s: %s handler %s failed", app.name, what, handler.__qualname__)

    # -- UI -----------------------------------------------------------------

    def routes(self, enter: EnterPage) -> dict[str, Callable[..., Any]]:
        """Every app's sub-pages, keyed by their client path."""
        return {
            app.url(info.path): wrap_page(info.handler, app, enter) for app in self.apps for info in app.pages.values()
        }

    async def render_header(self, shown: NiceApp, path: str) -> None:
        """Every app's ``@header`` handlers, for any shown page: they get the app
        whose page is shown and the page path."""
        for app in self.apps:
            await self._render(app, "header", app.header_handlers, shown, path)

    async def render_header_menu(self, app: NiceApp) -> None:
        """The shown app's ``@header_menu`` handlers."""
        await self._render(app, "header_menu", app.header_menu_handlers)

    def with_right_panel(self) -> list[NiceApp]:
        """The apps with a tab in the right drawer."""
        return [a for a in self.apps if a.right_panel_handlers]

    async def render_right_panel(self, app: NiceApp, tab: Any, shown: NiceApp, path: str) -> None:
        """``app``'s ``@right_panel`` handlers, inside its tab panel."""
        await self._render(app, "right_panel", app.right_panel_handlers, tab, shown, path)

    async def _render(self, app: NiceApp, what: str, handlers: list[Callable[..., Any]], *args: Any) -> None:
        from nicegui import ui

        for handler in handlers:
            try:
                await call(handler, *args)
            except Exception as e:  # noqa: BLE001
                log.exception("app %s: %s handler %s failed", app.name, what, handler.__qualname__)
                ui.label(f"{app.name}: {type(e).__name__}").classes("text-negative").mark(f"app-error-{app.name}")

    def has_widget(self, widget_id: str) -> bool:
        app_name, name = parse_widget_id(widget_id)
        return any(a.name == app_name and name in a.widgets for a in self.apps)

    def widget_info(self, widget_id: str) -> WidgetInfo:
        """A widget's metadata; raises :class:`WidgetNotFound`."""
        app_name, name = parse_widget_id(widget_id)
        try:
            app = self.get_app(app_name)
        except LookupError as e:
            raise WidgetNotFound(f"{widget_id}: {e}") from None
        info = app.widgets.get(name)
        if info is None:
            raise WidgetNotFound(
                f"{widget_id}: app {app_name!r} has no widget {name!r} (widgets: {sorted(app.widgets)})"
            )
        return info

    def all_widgets(self) -> list[tuple[str, WidgetInfo]]:
        """Every loaded app's widgets, with their ids, in app then declaration order."""
        return [(app.widget_id(name), info) for app in self.apps for name, info in app.widgets.items()]

    def widget_offers(self, context: str, item: Any) -> list[tuple[str, WidgetInfo]]:
        """The widgets offered in action context ``context`` (full name) for ``item``: a host
        such as the home screen adds one with ``info.options_of(item)`` (client API 3.3)."""
        return [(wid, info) for wid, info in self.all_widgets() if info.offered(context, item)]

    def render_widget(self, widget_id: str, **kwargs: Any) -> Any:
        """Build a widget in the current UI context; raises :class:`WidgetNotFound`
        or :class:`~tgzr.edge.nice_client.apps.WidgetOptionsInvalid`."""
        return self.widget_info(widget_id).render(widget_id, **kwargs)


def builtin_apps() -> list[LoadedPlugin]:
    """The client's own apps, as loaded plugins (their names are reserved).
    Built fresh for each manager: no module-level app instances."""
    from tgzr.edge.nice_client import apps_launcher, manage

    found = [
        LoadedPlugin(m.build_app(), "builtin", "tgzr.edge.nice_client", __version__) for m in (apps_launcher, manage)
    ]
    assert [p.app.name for p in found] == list(BUILTIN_APP_NAMES)
    return found
