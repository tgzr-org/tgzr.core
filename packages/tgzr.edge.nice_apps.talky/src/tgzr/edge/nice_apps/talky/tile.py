"""The conversation tile: a home screen widget offered in a conversation's title menu (Add to
Home Screen). It opens the conversation's full view, and counts its unread mentions."""

from __future__ import annotations

import logging
from typing import Annotated

from nicegui import ui
from pydantic import BaseModel, Field
from tgzr.edge.nice_apps.talky.app import ConversationRef, app, inbox
from tgzr.edge.nice_client.runtime import io
from tgzr.libs.nice.controls.pydantic_ui import ColorField
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.contract.builtins.entities import PATH_SEPARATOR

log = logging.getLogger(__name__)


class ConversationTile(BaseModel):
    entity_id: str = Field(default="", description="The conversation's entity (its id)")
    label: str = Field(default="", description="Its name on the tile, as written (empty: the entity's path)")
    color: Annotated[str, ColorField.Options()] = Field(default="", description="The icon's color (CSS)")


@app.widget(
    "conversation",
    title="Conversation",
    icon="forum",
    description="Opens a Talky conversation.",
    options=ConversationTile,
    item=ConversationRef,
    offered_in=["talky.conversation"],
    options_for=lambda ref: ConversationTile(entity_id=ref.entity_id),
)
def conversation_tile(options: ConversationTile) -> None:
    if not options.entity_id:
        with ui.column().classes("w-full h-full items-center justify-center gap-1 opacity-60").mark("talky-tile-unset"):
            ui.icon("help_outline").classes("text-3xl")
            ui.label("Choose an entity in this tile's options").classes("text-xs text-center")
        return
    entity_id = options.entity_id
    with (
        ui.link(target=app.url(f"/c/{entity_id}"))
        .classes("no-underline text-inherit w-full h-full flex flex-col items-center justify-center gap-1 relative")
        .mark(f"talky-tile-{entity_id}")
    ):
        icon = ui.icon("forum").classes("text-4xl")
        if options.color:
            icon.style(f"color: {options.color}")
        ui.badge(color="negative").classes("absolute top-1 right-1").mark("talky-tile-badge").bind_text_from(
            inbox, "version", backward=lambda _v: str(_unread(entity_id) or "")
        ).bind_visibility_from(inbox, "version", backward=lambda _v: bool(_unread(entity_id)))
        if options.label:
            ui.label(options.label).classes("text-sm text-center leading-tight break-all").mark("talky-tile-label")
        else:
            _live_path(entity_id)


def _unread(entity_id: str) -> int:
    """Unread mentions of the member in this conversation."""
    return inbox.unread_by_entity.get(entity_id, 0)


def _live_path(entity_id: str) -> None:
    """The entity's path, read when the tile is shown (a rename shows at once)."""
    label = ui.label(entity_id).classes("text-sm text-center leading-tight break-all").mark("talky-tile-path")

    async def named() -> None:
        session = app.context.runtime.session if app.context is not None else None
        try:
            chain = await io(session.q, entities.path, {"id": entity_id}) if session is not None else []
        except Exception as e:  # noqa: BLE001 - gone, or not readable by this member
            log.info("conversation tile %s: %s", entity_id, e)
            chain = []
        if label.is_deleted:
            return
        label.set_text(PATH_SEPARATOR.join(r.code for r in chain) if chain else "Not available")

    ui.timer(0.01, named, once=True)
