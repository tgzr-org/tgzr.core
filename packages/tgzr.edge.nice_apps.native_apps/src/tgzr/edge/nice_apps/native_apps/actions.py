"""Actions of native app plugins (V3-D61): "Open in <App>" on any entity.

A plugin package gives its action package (entry point group ``tgzr.edge.actions``)::

    # studio_krita/actions.py: imported by the client only
    from tgzr.edge.nice_apps.native_apps.actions import actions_for

    from .plugin import Krita

    package = actions_for(Krita)

    # pyproject.toml
    [project.entry-points."tgzr.edge.actions"]
    native_app_krita = "studio_krita.actions:package"

The action runs the app in the entity's context through Native Apps (the client's
:class:`~tgzr.libs.native_apps.NativeApps`); a run that cannot start says why.
"""

from __future__ import annotations

from tgzr.edge.nice_client.actions import Action, ActionCtx, ActionPackage, ActionResult, action
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.runtime import io
from tgzr.libs.native_apps import NativeApp, NativeAppError

from .core import native_apps_of, started_message

__all__ = ["ENTITY_CONTEXTS", "GROUP", "actions_for", "open_action"]

GROUP = "native_apps"  # the menu section of every native app action
# Where an entity's native app actions show: the entity menus, not the entity browser's details pane.
ENTITY_CONTEXTS = [
    "entity_browser.entity_menu",
    "manage.entity_path",
    "manage.context",
    "native_apps.environment_user",
    "processes.entity",
    "messages.entity",
    "entity_collections.member_entity",
    "talky.entity",
]


def open_action(plugin: type[NativeApp]) -> Action:
    """The "Open in <App>" action: runs the app in the entity's context."""

    @action(
        f"open_{plugin.name}",
        title=f"Open in {plugin.title}",
        icon="launch",
        tooltip=f"Start {plugin.title} in this entity's context",
        contexts=ENTITY_CONTEXTS,
        item=EntityRef,
        selection="any",
        group=GROUP,
    )
    async def open_in(ctx: ActionCtx) -> ActionResult | None:
        entity = ctx.item
        if not isinstance(entity, EntityRef):
            return ActionResult.notify("Pick an entity first", "warning")
        try:
            record = await io(native_apps_of(ctx.app).run, plugin.name, entity.id)
        except NativeAppError as e:
            return ActionResult.notify(str(e), "negative")
        return ActionResult.notify(*started_message(record, plugin.title, entity.label))

    return open_in


def actions_for(plugin: type[NativeApp]) -> ActionPackage:
    """The action package of a native app plugin."""
    return ActionPackage(f"native_app_{plugin.name}", actions=[open_action(plugin)], title=plugin.title)
