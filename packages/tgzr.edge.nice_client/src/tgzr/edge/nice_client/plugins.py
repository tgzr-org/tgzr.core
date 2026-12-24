"""Client plugins (D48, D51): app plugins.

The org decides which plugins a client venv holds (its ``edge_requirements``
query); the client loads what is installed there.

A plugin distribution declares entry points in the group
:data:`ENTRY_POINT_GROUP`. Each gives an :class:`AppPlugin` whose
``get_app()`` returns the plugin's :class:`~tgzr.edge.nice_client.apps.NiceApp`
(see that module for what an app declares). Loading goes through
:class:`tgzr.libs.plugins.PluginManager`, so an entry point may give
an :class:`AppPlugin`, a subclass of it (built without arguments), a list of
these, or a callable returning one::

    [project.entry-points."tgzr.edge.nice_client.plugins"]
    acme = "acme_app:AcmePlugin"

    # acme_app/__init__.py
    from tgzr.edge.nice_client.apps import NiceApp
    from tgzr.edge.nice_client.plugins import AppPlugin

    app = NiceApp("acme", title="Acme", client_api=">=4,<5")

    class AcmePlugin(AppPlugin):
        def get_app(self) -> NiceApp:
            return app

The app's ``client_api`` is the range of :data:`CLIENT_API_VERSION` it
supports; the client refuses the others. The plugin name is the app name, so
two plugins cannot give apps of the same name. Plugins do not depend on
``tgzr.edge.nice_client`` in their package metadata: the user's client spec
chooses the client version and the org's resolution never sees it.

A plugin that fails to load, or whose ``@setup`` fails, is refused (shown on
Manage's Plugins page); it never stops the client. The names of the builtin
apps (:data:`BUILTIN_APP_NAMES`) are reserved.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from importlib.metadata import EntryPoint

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import Version
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.libs.plugins import (
    BrokenPlugin,
    BrokenStage,
    Plugin,
    PluginManager,
    PluginOrigin,
    PluginRefused,
)

log = logging.getLogger("tgzr.edge.nice_client.plugins")

ENTRY_POINT_GROUP = "tgzr.edge.nice_client.plugins"
CLIENT_API_VERSION = "4.0"  # 4.0 (v0.400, V3-D84/D85): no roles (session.groups(), session.relations(), Profile.relations), run_query/run_command removed, agent.run/agent.context removed (no environment profiles); 3.8: settings field editors (tgzr.edge.nice_client.settings_schema, settings_editors: fields_of, make_editor, Hints, EditorInvalid), schema_model keeps a field's "format" ("color": a color picker); 3.7: presence modes (live.presence, live.focused, live.mode, live.set_mode), Host notifications silenced by the user card (V3-D82); 3.6: live channel (app.on_live, app.context.live), app.show_right_panel, app.require_agreement (V3-D77, V3-D78); 3.5: entity actions on EntityPath (manage.entity_path, actions=, also=), ActionContextMenu(also=); 3.4: tgzr.edge.nice_client.entity_path (EntityPath), ActionMenu(also=), address.push_address; 3.3: widgets offered for items (item=, offered_in=, options_for=, widget_offers); 3.2: actions (V3-D58); 3.1: app.context.settings, ServicePackage, agent.run(background=, entry=) (0.328)
BUILTIN_APP_NAMES = ("apps", "manage")  # the client's own apps: no plugin may use these names


def _app_of(plugin: AppPlugin) -> NiceApp:
    app = plugin.get_app()
    if not isinstance(app, NiceApp):
        raise PluginRefused(f"get_app() returned a {type(app).__name__}, not a NiceApp")
    return app


class AppPlugin(Plugin):
    """Base class of a client plugin: gives the plugin's app."""

    def get_app(self) -> NiceApp:
        raise NotImplementedError(f"{type(self).__qualname__} must implement get_app()")

    def plugin_name(self) -> str:
        return _app_of(self).name


class StaticAppPlugin(AppPlugin):
    """An :class:`AppPlugin` around an existing app (tests, embedding)."""

    def __init__(self, app: NiceApp) -> None:
        self._app = app

    def get_app(self) -> NiceApp:
        return self._app


@dataclass(frozen=True)
class LoadedPlugin:
    app: NiceApp
    entry_point: str  # "name = module:attr"
    distribution: str
    version: str


@dataclass(frozen=True)
class RefusedPlugin:
    entry_point: str
    distribution: str
    version: str
    reason: str


@dataclass
class PluginReport:
    loaded: list[LoadedPlugin] = field(default_factory=list)
    refused: list[RefusedPlugin] = field(default_factory=list)
    # Keeps the manager alive, so it stays in PluginManagerRegistry reports.
    manager: ClientPluginManager | None = field(default=None, repr=False, compare=False)

    def refuse(self, loaded: LoadedPlugin, reason: str) -> None:
        self.loaded.remove(loaded)
        self.refused.append(RefusedPlugin(loaded.entry_point, loaded.distribution, loaded.version, reason))


class ClientPluginManager(PluginManager[AppPlugin]):
    EP_GROUP = ENTRY_POINT_GROUP

    def validate(self, plugin: AppPlugin) -> None:
        app = _app_of(plugin)
        if app.name in BUILTIN_APP_NAMES:
            raise PluginRefused(f"the app name {app.name!r} is reserved for the client's builtin app")
        try:
            supported = SpecifierSet(app.client_api)
        except InvalidSpecifier:
            raise PluginRefused(f"invalid client_api {app.client_api!r}") from None
        if Version(CLIENT_API_VERSION) not in supported:
            raise PluginRefused(f"supports client API {app.client_api}, this client provides {CLIENT_API_VERSION}")


_STAGE_PREFIX = {BrokenStage.LOAD: "import failed: ", BrokenStage.RESOLVE: "invalid entry point: "}


def _dist(origin: PluginOrigin | None) -> tuple[str, str]:
    if origin is None:
        return "?", "?"
    return origin.distribution or "?", origin.version or "?"


def _refused(b: BrokenPlugin) -> RefusedPlugin:
    return RefusedPlugin(b.origin.entry_point, *_dist(b.origin), _STAGE_PREFIX.get(b.stage, "") + b.reason)


def load_plugins(eps: Iterable[EntryPoint] | None = None) -> PluginReport:
    """Load every plugin entry point; never raises for a bad plugin."""
    manager = ClientPluginManager(eps)
    return PluginReport(
        loaded=[
            LoadedPlugin(p.get_app(), p.plugin_origin.entry_point, *_dist(p.plugin_origin))  # type: ignore[union-attr]
            for p in manager.get_plugins()
        ],
        refused=[_refused(b) for b in manager.get_broken_plugins()],
        manager=manager,
    )
