"""The entity settings example: settings inherited down the entity tree (V3-D49).

The org module ``tgzr.orgs.modules.entity_settings_example`` declares the settings key
``entity_settings_example.look`` (a color and a tag list); this app shows and edits it for the
context the user picked in the header (the org root without one). An app needing settings
needs its module on the org: without it the page says so (``app.modules_available``).

==============================================  ==================================================
``app.modules_available(MODULES)``              "the org lacks the module" in the page
``session.settings_explain(contract.look, id)`` the effective values and where each field comes from
``settings.Value.set`` / ``unset``              "Set here" (one field) and "Reset to inherited"
``@app.on_org_events("settings.Value")``        values changed anywhere in the org: shown again
``@app.on_context_change``                      another entity picked in the header: shown again (none in the address)
``EntityPath`` (client API 3.5)                 the entity's path; a crumb or a child picked: edited instead
``push_address`` (client API 3.4)               the edited entity in the address (``?at=<id>``); none
                                                there: the current entity
==============================================  ==================================================

Each field is inherited on its own: a shot can set its color and keep its project's tags. A
tag list set on a level replaces the inherited one (lists are not merged). To read the values
typed elsewhere in an app, ``app.context.settings(contract.look)`` gives an ``EntityLook``.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from nicegui import ui
from tgzr.edge.nice_client.address import push_address
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.entity_path import EntityPath
from tgzr.edge.nice_client.runtime import POLL_INTERVAL, io
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.contract.builtins.entities import EntityRef
from tgzr.orgs.contract.builtins.settings import SetSettings, UnsetSettings, set_settings, unset_settings
from tgzr.orgs.modules.entity_settings_example import contract

log = logging.getLogger("tgzr.edge.nice_apps.entity_settings_example")

app = NiceApp(
    "entity_settings_example",
    title="Entity Settings Example",
    description="A color and tags per entity, inherited down the entity tree: an example of settings.",
    icon="palette",
    client_api=">=3.5,<4",  # 3.1: settings (V3-D49); 3.5: EntityPath with its entities' actions
)

# The org module this app needs (any version: the key has kept its fields since it exists).
MODULES = [contract.NAMESPACE]
ROOT = "org:self"  # the level of the org root in the answer's sources
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


@dataclass
class State:
    """Counts what may change the shown values; open pages follow it."""

    changes: int = 0


state = State()


@app.on_org_events("settings.Value")
def settings_changed(_events: list[Any]) -> None:
    """Values changed somewhere in the org (the user's own changes too)."""
    state.changes += 1


@app.on_context_change
def context_changed(_entity: Any) -> None:
    state.changes += 1


def origin(explain: Any, field: str, here: str) -> str:
    """Where a field's effective value comes from, in words."""
    source = explain.sources.get(field)
    if source is None:
        return "default"
    if source.level == here:
        return "set here"
    return f"from {source.label}"


@app.page("/", title="Entity settings")
async def page(at: str = "") -> None:
    """The settings of the entity ``at`` (the address's), else of the current entity, else of
    the organization."""
    if not await app.modules_available(MODULES):
        return
    ui.label("Entity settings").classes("text-2xl")
    body = ui.column().classes("w-full gap-4").mark("ese-body")
    seen = {"changes": -1}
    edited = {"id": at}  # the address's entity; "": the current entity
    client = ui.context.client

    def edited_id() -> str | None:
        """The entity whose settings are shown; None: the organization."""
        entity = app.context.entity
        return edited["id"] or (entity.id if entity is not None else None)

    async def pick(entity: EntityRef) -> None:
        """A crumb or a child picked: edited instead, in the address (the context unchanged)."""
        edited["id"] = entity.id
        push_address(app.url(f"/?at={entity.id}"), client=client)
        await show()

    async def write(change: Callable[[str | None], Any]) -> None:
        """Send one settings command for the shown level; a refusal is told, not raised."""
        try:
            await io(change, edited_id())
        except Exception as e:  # noqa: BLE001 - told to the user (a refusal, the org down)
            ui.notify(f"Not changed: {e}", type="negative")
            return
        await show()

    def set_here(values: dict[str, Any]) -> Callable[[], Awaitable[None]]:
        def send(entity_id: str | None) -> Any:
            payload = SetSettings(entity_id=entity_id, key=contract.look.name, values=values)
            return app.context.session.command(set_settings, payload)  # type: ignore[union-attr]

        return lambda: write(send)

    def reset(field: str) -> Callable[[], Awaitable[None]]:
        def send(entity_id: str | None) -> Any:
            payload = UnsetSettings(entity_id=entity_id, key=contract.look.name, fields=[field])
            return app.context.session.command(unset_settings, payload)  # type: ignore[union-attr]

        return lambda: write(send)

    async def show() -> None:
        seen["changes"] = state.changes
        entity_id = edited_id()
        here = entity_id or ROOT
        session = app.context.session
        try:
            if session is None:
                raise RuntimeError("not signed in")
            explain = await io(session.settings_explain, contract.look, entity_id)
            chain = await io(session.query, entities.path, {"id": entity_id}) if entity_id else []
        except Exception as e:  # noqa: BLE001 - told in the page
            body.clear()
            with body:
                ui.label(f"The settings could not be read: {e}").classes("text-negative").mark("ese-error")
            return
        if explain is None or chain is None:  # the client is stopping (io_bound gives None)
            return
        look = contract.look.validate(explain.values)
        body.clear()
        with body:
            if not entity_id:
                ui.label("Settings of the organization").classes("text-lg").mark("ese-where")
                ui.label("Pick an entity in the header to see and change its own.").classes("opacity-70")
            else:  # its path: a crumb or a child picked becomes the context
                with ui.row().classes("items-center gap-2 no-wrap").mark("ese-where"):
                    ui.label("Settings of").classes("text-lg")
                    EntityPath(session, chain, on_pick=pick, marker="ese-path")
            _color_card(look.color, origin(explain, "color", here), set_here, reset)
            _tags_card(look.tags, origin(explain, "tags", here), set_here, reset)

    async def tick() -> None:
        if state.changes != seen["changes"]:
            await show()

    await show()
    ui.timer(POLL_INTERVAL, tick)


Setter = Callable[[dict[str, Any]], Callable[[], Awaitable[None]]]
Resetter = Callable[[str], Callable[[], Awaitable[None]]]


def _field_header(title: str, where: str, field: str, reset: Resetter) -> None:
    with ui.row().classes("items-center gap-3 w-full"):
        ui.label(title).classes("font-medium")
        ui.label(where).classes("text-sm opacity-70").mark(f"ese-{field}-origin")
        if where == "set here":
            ui.button("Reset to inherited", icon="undo", on_click=reset(field)).props("flat dense").mark(
                f"ese-{field}-reset"
            )


def _color_card(color: str, where: str, set_here: Setter, reset: Resetter) -> None:
    with ui.card().classes("w-full"):
        _field_header("Color", where, "color", reset)
        with ui.row().classes("items-center gap-3"):
            ui.element("div").classes("w-10 h-10 rounded").style(f"background-color: {color}").mark("ese-swatch")
            picker = ui.color_input("Color", value=color).classes("w-48").mark("ese-color")

            async def apply() -> None:
                value = (picker.value or "").strip()
                if not COLOR_RE.match(value):
                    ui.notify("A color is #rrggbb, for example #ff8800", type="warning")
                    return
                await set_here({"color": value.lower()})()

            ui.button("Set here", on_click=apply).props("flat dense").mark("ese-color-set")


def _tags_card(tags: list[str], where: str, set_here: Setter, reset: Resetter) -> None:
    with ui.card().classes("w-full"):
        _field_header("Tags", where, "tags", reset)
        with ui.row().classes("items-center gap-2"):
            if not tags:
                ui.label("No tags").classes("opacity-60").mark("ese-no-tags")
            for tag in tags:
                ui.chip(tag, removable=True, on_value_change=_remover(tag, tags, set_here)).props("dense").mark(
                    f"ese-tag-{tag}"
                )
        with ui.row().classes("items-center gap-2"):
            new = ui.input("New tag").props("dense").mark("ese-new-tag")

            async def add() -> None:
                tag = (new.value or "").strip()
                if not tag or tag in tags:
                    return
                await set_here({"tags": [*tags, tag]})()

            new.on("keydown.enter", add)
            ui.button("Add here", icon="add", on_click=add).props("flat dense").mark("ese-add-tag")
        ui.label(
            "Adding or removing a tag sets the whole list here: it replaces the inherited one (lists are not merged)."
        ).classes("text-sm opacity-70")


def _remover(tag: str, tags: list[str], set_here: Setter) -> Callable[[Any], Awaitable[None]]:
    """A chip's remove handler (a closure: NiceGUI passes the event as the first argument)."""

    async def removed(e: Any) -> None:
        if not e.value:
            await set_here({"tags": [t for t in tags if t != tag]})()

    return removed
