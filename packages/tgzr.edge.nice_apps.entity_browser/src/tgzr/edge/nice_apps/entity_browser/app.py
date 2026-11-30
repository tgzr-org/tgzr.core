"""The ``NiceApp``, its settings document and the state its pages follow."""

from __future__ import annotations

import logging
from typing import Any

from tgzr.edge.nice_apps.entity_browser.model import Settings
from tgzr.edge.nice_client.actions import ActionCtx, ActionResult
from tgzr.edge.nice_client.apps import NiceApp, Panel, ShellLayout
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.user_documents import DocumentInvalid

log = logging.getLogger("tgzr.edge.nice_apps.entity_browser")

app = NiceApp(
    "entity_browser",
    title="Entity Browser",
    description="Browse the org's entities in columns, search them, and see their details.",
    icon="view_column",
    client_api=">=3.2,<4",  # 3: the context (Use as context), OrgSession; 3.2: action contexts
    # The columns need the width: the left drawer starts hidden (its toggle stays).
    layout=ShellLayout(left_drawer=Panel(open=False)),
)

# Where other packages' actions show (V3-D58): part of this app's API.
detail_pane = app.action_context(
    "detail_pane",
    kind="toolbar",
    item=EntityRef,
    title="Entity details",
    description="The selected entity's details pane",
)
entity_menu = app.action_context(
    "entity_menu",
    kind="menu",
    item=EntityRef,
    title="Entity menu",
    description="Right click on an entity in the columns",
)


def _already_the_context(ctx: ActionCtx) -> bool | str:
    current = ctx.app.entity if ctx.app is not None else None
    return "Already the context" if current is not None and current.id == ctx.item.id else True


@app.action(
    "use_as_context",
    title="Use as context",
    icon="my_location",
    contexts=["entity_browser.*"],
    item=EntityRef,
    order=1000,  # first: this app's own
    enabled=_already_the_context,
    tooltip="Make this entity the client's context",
)
def use_as_context(ctx: ActionCtx) -> ActionResult:
    """The entity becomes the client's context (the header's picker shows it)."""
    assert ctx.app is not None
    ctx.app.set_entity(ctx.item)
    return ActionResult.notify(f"Context: {ctx.item.label}")


# The display options: the top bar and the Settings page edit the same document,
# kept for the user and synced by the org to their other machines.
settings = app.document("settings", Settings)


class State:
    """Process-wide state (one client process serves one user)."""

    def __init__(self) -> None:
        self.revision = 0  # counts the settings' changes: open pages follow it

    def changed(self) -> None:
        self.revision += 1


state = State()


def current_settings() -> Settings:
    """The user's settings; the defaults when the stored document cannot be used."""
    try:
        return settings.load()
    except DocumentInvalid as e:
        log.warning("entity browser: using the default settings: %s", e)
        return Settings()


def save_settings(**changes: Any) -> Settings:
    """Change some settings (the top bar's options) and save them."""
    value = Settings.model_validate(current_settings().model_dump() | changes)
    settings.save(value)
    state.changed()
    return value


@settings.on_change
def settings_changed_elsewhere(value: Settings) -> None:
    """Another machine of the user changed (or deleted) the settings."""
    state.changed()
