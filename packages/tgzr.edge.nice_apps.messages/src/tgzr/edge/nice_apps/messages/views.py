"""What the inbox, the outbox and the mini inbox share: a message's line, its body, its entity,
the commands on a delivery."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_apps.messages.app import app, refresh_counts, session, state
from tgzr.edge.nice_apps.messages.model import Settings, style_of
from tgzr.edge.nice_client.context import EntityRef
from tgzr.libs.nice.controls.mentions import render_mentions
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.modules.messages import contract

log = logging.getLogger("tgzr.edge.nice_apps.messages")

ERASED = "(erased)"


def when(t: datetime) -> str:
    """``14:05`` today, ``Nov 24`` this year, ``2025-11-24`` before."""
    local = t.astimezone()
    now = datetime.now().astimezone()
    if local.date() == now.date():
        return local.strftime("%H:%M")
    if local.year == now.year:
        return local.strftime("%b %d")
    return local.strftime("%Y-%m-%d")


def category_icon(settings: Settings, category: str) -> ui.icon:
    style = style_of(settings, category)
    icon = ui.icon(style.icon)
    if style.color.startswith("#"):
        icon.style(f"color: {style.color}")
    elif style.color:
        icon.classes(f"text-{style.color}")
    return icon


def category_label(category: str) -> str:
    return category or "Inbox"


def delivery_item(
    row: contract.DeliveryRow,
    settings: Settings,
    *,
    selected: bool = False,
    on_click: Callable[..., Any] | None = None,
    marker: str = "messages-row",
) -> ui.item:
    """A delivery in a list: unread in bold, its category's icon, from, subject, when.
    Marked ``<marker>-<delivery id>``."""
    item = ui.item(on_click=on_click).props("clickable" + (" active" if selected else "")).mark(f"{marker}-{row.id}")
    with item:
        with ui.item_section().props("avatar"):
            category_icon(settings, row.category).tooltip(category_label(row.category))
        with ui.item_section():
            ui.item_label(row.sender_name).classes("font-bold" if not row.read else "")
            ui.item_label(row.subject or ERASED).props("caption lines=1").classes(
                "font-bold text-[inherit]" if not row.read else ""
            )
        with ui.item_section().props("side top"):
            ui.item_label(when(row.sent_at)).props("caption")
            if row.archived:
                ui.icon("archive", size="xs").classes("opacity-60").tooltip("Archived")
            elif not row.read:
                ui.badge(color="primary").props("rounded").classes("w-2 h-2 p-0").mark("messages-unread-dot")
    return item


# -- entities --------------------------------------------------------------------------------


def _entity(entity_id: str) -> EntityRef | None:
    s = session()
    if s is None:
        return None
    chain = s.q(entities.path, {"id": entity_id})
    return EntityRef.from_row(chain[-1], " / ".join(r.code for r in chain)) if chain else None


async def entity_ref(entity_id: str) -> EntityRef | None:
    try:
        return await run.io_bound(_entity, entity_id)
    except Exception as e:  # noqa: BLE001 - gone, or not readable by this user
        log.info("messages: entity %s: %s", entity_id, e)
        return None


async def use_entity(entity_id: str) -> None:
    """Make the entity the user's context (their other apps follow)."""
    ref = await entity_ref(entity_id)
    if ref is None:
        ui.notify("This entity is not available to you", type="warning")
        return
    app.context.set_entity(ref)
    ui.notify(f"Context: {ref.label}")


def entity_chip(entity_id: str) -> None:
    """The message's entity: its path once known; a click makes it the context."""
    chip = ui.chip(entity_id, icon="label", on_click=lambda: use_entity(entity_id)).props("outline dense")
    chip.mark("messages-entity").tooltip("Use as context")

    async def named() -> None:
        ref = await entity_ref(entity_id)
        if ref is not None and not chip.is_deleted:
            chip.set_text(ref.label)

    ui.timer(0.01, named, once=True)


async def open_mention(mention: str) -> None:
    """A mention in a body was clicked: an entity becomes the context."""
    kind, _, ident = mention.partition(":")
    if kind == "entity":
        await use_entity(ident)


# -- bodies ----------------------------------------------------------------------------------


async def _bearer() -> dict[str, str]:
    s = session()
    token = await run.io_bound(s.tokens.access_token) if s is not None else ""
    return {"Authorization": f"Bearer {token}"} if token else {}


def body(body_text: str | None, body_format: contract.BodyFormat) -> None:
    """Markdown with mentions (sanitized: someone else wrote it), or a remote UI whose every
    action asks the reader first (V3-D45)."""
    if body_text is None:
        ui.label("This message was erased.").classes("opacity-60 italic")
        return
    if body_format == "remote_ui":
        from tgzr.libs.nice.tools.remote_ui import RemoteRenderer, RemoteUIError

        renderer = RemoteRenderer(base_url=app.context.org_url, headers=_bearer, confirm_actions=True)
        with ui.column().classes("w-full").mark("messages-body-ui"):
            try:
                import json

                renderer.render(json.loads(body_text))
            except (ValueError, RemoteUIError) as e:
                ui.label(f"This message cannot be shown: {e}").classes("text-negative")
        return
    render_mentions(body_text, on_click=open_mention).classes("w-full").mark("messages-body")


# -- commands on a delivery ------------------------------------------------------------------


async def act(ref: Any, delivery_id: str, payload: Any = None, *, quiet: bool = False) -> bool:
    """Run a command on one of the user's deliveries; the counts and the pages follow."""
    s = session()
    if s is None:
        return False
    try:
        await run.io_bound(lambda: s.c(ref, payload or {}, aggregate_id=delivery_id))
    except Exception as e:  # noqa: BLE001 - said to the user
        if not quiet:
            ui.notify(f"Not done: {e}", type="negative")
        return False
    await run.io_bound(refresh_counts)  # the org event follows too; this is at once
    state.changed()
    return True
