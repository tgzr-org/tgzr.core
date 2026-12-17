"""The ``NiceApp``, its preferences document and the state its pages follow."""

from __future__ import annotations

import logging
from typing import Annotated, Any

from nicegui import ui
from pydantic import BaseModel, Field
from tgzr.edge.nice_apps.entity_browser.model import Preferences
from tgzr.edge.nice_client.actions import ActionCtx, ActionResult
from tgzr.edge.nice_client.apps import NiceApp, Panel, ShellLayout
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.runtime import POLL_INTERVAL, io
from tgzr.edge.nice_client.user_documents import DocumentInvalid
from tgzr.libs.naming import NamingError, NamingService
from tgzr.libs.nice.controls.pydantic_ui import ColorField
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.contract.builtins.entities import PATH_SEPARATOR
from tgzr.orgs.modules.storage.contract import StorageItemRef

log = logging.getLogger("tgzr.edge.nice_apps.entity_browser")

app = NiceApp(
    "entity_browser",
    title="Entity Browser",
    description="Browse the org's entities in columns, search them, and see their details.",
    icon="view_column",
    client_api=">=3.3,<4",  # 3: the context (Make current), OrgSession; 3.2: action contexts; 3.3: the entity tile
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


# -- the context in the header (every page; the user's setting "context_in_header") --------------


@app.widget(
    "context", title="Context", icon="account_tree", description="The current context; opens the browser there."
)
def context_chip() -> None:
    from nicegui import ui

    runtime = app.context.runtime
    chip = (
        # The theme's accent: the header is drawn in the chrome color. Outlined: text and icon in
        # the accent, readable on a light accent too.
        ui.chip("", icon="account_tree", color="accent", on_click=lambda: ui.navigate.to(app.url("/")))
        .props("outline dense")
        .tooltip("The context: opens the Entity Browser there")
        .mark("context-chip")
    )
    seen = {"revision": -1}

    def show() -> None:
        seen["revision"] = runtime.context.revision
        entity = runtime.context.entity
        chip.set_text(entity.label if entity else "No context")

    def tick() -> None:
        if runtime.context.revision != seen["revision"]:
            show()

    show()
    ui.timer(POLL_INTERVAL, tick)


@app.header
def context_in_header(shown: NiceApp, path: str) -> None:
    from nicegui import ui

    box = ui.element("div").mark("header-context")
    seen = {"revision": -1}

    def follow() -> None:  # the setting changed here or on another machine
        if state.revision != seen["revision"]:
            seen["revision"] = state.revision
            box.set_visibility(current_preferences().context_in_header)

    with box:
        app.render_widget("widget:entity_browser:context")
    follow()
    ui.timer(POLL_INTERVAL, follow)


def _already_the_context(ctx: ActionCtx) -> bool | str:
    current = ctx.app.entity if ctx.app is not None else None
    return "Already the context" if current is not None and current.id == ctx.item.id else True


@app.action(
    "use_as_context",  # the id predates the title: users' switches and markers keep it
    title="Make current",
    icon="my_location",
    # Its own contexts, and where other apps show an entity: any entity path (manage.entity_path), a
    # native app environment's users, a run's entity, a message's entity.
    contexts=[
        "entity_browser.*",
        "manage.entity_path",
        "native_apps.environment_user",
        "processes.entity",
        "messages.entity",
        "talky.entity",
    ],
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


@app.action(
    "show_in_browser",
    title="Show in Entity Browser",
    icon="view_column",
    # Where other apps show an entity: any entity path, the users of a native app environment, a
    # run's entity, a message's entity, a collection's member or a view's entity, an entity named
    # in a Talky message.
    contexts=[
        "manage.entity_path",
        "native_apps.environment_user",
        "processes.entity",
        "messages.entity",
        "entity_collections.member_entity",
        "talky.entity",
    ],
    item=EntityRef,
    tooltip="Open the Entity Browser on this entity (the context does not change)",
)
def show_in_browser(ctx: ActionCtx) -> ActionResult:
    """The Browse page, open on the entity; the client's context stays as it is."""
    return ActionResult.navigate(app.url(f"/?entity={ctx.item.id}"))


naming = app.require(NamingService)  # the entity of a storage item's path (V3-D64)


@app.action(
    "show_storage_item",
    title="Show in Entity Browser",
    icon="view_column",
    contexts=["storage.item_menu"],  # a file or folder in the Storage app's browser
    item=StorageItemRef,
    modules=["naming"],
    tooltip="Open the Entity Browser on the entity this path belongs to (named by the project's scheme)",
)
async def show_storage_item(ctx: ActionCtx) -> ActionResult:
    """The entity whose folder holds the item: the deepest one its storage path names (a file
    of the entity, or a folder below its own, belongs to it)."""
    try:
        located = await io(lambda: naming.get().entity_of(ctx.item.path, allow_partial_match=True))
    except NamingError as e:
        return ActionResult.notify(str(e), type="warning")
    return ActionResult.navigate(app.url(f"/?entity={located.entity.id}"))


# The display options: the top bar and the Preferences page edit the same document,
# kept for the user and synced by the org to their other machines.
preferences = app.document("preferences", Preferences)


class State:
    """Process-wide state (one client process serves one user)."""

    def __init__(self) -> None:
        self.revision = 0  # counts the preferences' changes: open pages follow it

    def changed(self) -> None:
        self.revision += 1


state = State()


def current_preferences() -> Preferences:
    """The user's preferences; the defaults when the stored document cannot be used."""
    try:
        return preferences.load()
    except DocumentInvalid as e:
        log.warning("entity browser: using the default preferences: %s", e)
        return Preferences()


def save_preferences(**changes: Any) -> Preferences:
    """Change some preferences (the top bar's options) and save them."""
    value = Preferences.model_validate(current_preferences().model_dump() | changes)
    preferences.save(value)
    state.changed()
    return value


@preferences.on_change
def preferences_changed_elsewhere(value: Preferences) -> None:
    """Another machine of the user changed (or deleted) the preferences."""
    state.changed()


# -- The entity tile (a widget, offered for entities: Add to Home Screen) --------------------------


class EntityTile(BaseModel):
    entity_id: str = Field(default="", description="The entity (its id)")
    label: str = Field(default="", description="Its name on the tile, as written (empty: its path, kept up to date)")
    color: Annotated[str, ColorField.Options()] = Field(
        default="", description="The icon's color (CSS); empty: the theme's"
    )


@app.widget(
    "entity",
    title="Entity",
    icon="view_column",
    description="Opens the Entity Browser on an entity.",
    options=EntityTile,
    item=EntityRef,
    offered_in=["entity_browser.entity_menu", "entity_browser.detail_pane"],
    options_for=lambda ref: EntityTile(entity_id=ref.id),  # no label: its path, read when shown
)
def entity_tile(options: EntityTile) -> None:
    if not options.entity_id:
        with ui.column().classes("w-full h-full items-center justify-center gap-1 opacity-60").mark("eb-tile-unset"):
            ui.icon("help_outline").classes("text-3xl")
            ui.label("Choose an entity in this tile's options").classes("text-xs text-center")
        return
    with (
        ui.link(target=app.url(f"/?entity={options.entity_id}"))
        .classes("no-underline text-inherit w-full h-full flex flex-col items-center justify-center gap-1")
        .mark(f"eb-tile-{options.entity_id}")
    ):
        icon = ui.icon("view_column").classes("text-4xl")
        if options.color:
            icon.style(f"color: {options.color}")
        if options.label:  # the user's: shown whole, as written
            ui.label(options.label).classes("text-sm text-center leading-tight break-all").mark("eb-tile-label")
            ui.tooltip(options.label)
        else:
            _live_path(options.entity_id)


def _live_path(entity_id: str) -> None:
    """The entity's path, read from the org when the tile is shown (a rename or a move shows at
    once): the codes above it small and dimmed, its own code below. Its id until the org
    answered; an entity that cannot be read says so."""
    above = ui.label("").classes("text-xs text-center leading-tight break-all opacity-60").mark("eb-tile-above")
    own = ui.label(entity_id).classes("text-sm text-center leading-tight break-all").mark("eb-tile-code")
    tip = ui.tooltip(entity_id)

    async def named() -> None:
        session = app.context.runtime.session
        try:
            chain = await io(session.q, entities.path, {"id": entity_id}) if session is not None else []
        except Exception as e:  # noqa: BLE001 - gone, or not readable by this user
            log.info("entity tile %s: %s", entity_id, e)
            chain = []
        if own.is_deleted:
            return
        if not chain:
            own.set_text("Not available")
            own.classes("text-warning")
            tip.set_text(f"{entity_id} cannot be found: it was removed, or you may not read it")
            return
        codes = [r.code for r in chain]
        above.set_text(PATH_SEPARATOR.join(codes[:-1]))
        own.set_text(codes[-1])
        tip.set_text(PATH_SEPARATOR.join(codes))

    ui.timer(0.01, named, once=True)
