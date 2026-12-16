"""How a message shows: author with a presence dot, markdown with mention chips, images, the
reply quote, reactions and the thread link; its menu is the ``talky.message`` context."""

from __future__ import annotations

import base64
import re
from collections.abc import Callable
from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_apps.talky.app import MessageRef, message_context, session, state
from tgzr.edge.nice_client.actions import ActionMenu
from tgzr.libs.nice.controls.mentions import render_mentions, to_display
from tgzr.orgs.modules.talky.contract import Attachment, MessageRow

EMOJIS = ["👍", "❤️", "😂", "🎉", "👀", "✅", "❌", "🙏", "🔥", "🤔"]
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/svg+xml"}
# Markdown images may only show blobs (attachments), never external URLs: no tracking pixels.
_MD_IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)]*)\)")
_HERE = re.compile(r"(?<![\w@])@here\b")

_images: dict[str, str] = {}  # sha256 -> data URL (content-addressed: never changes)


CSS = """
.talky-scroll .q-scrollarea__content { width: 100%; max-width: 100%; }
.talky-message { min-width: 0; }
.talky-body { overflow-wrap: anywhere; min-width: 0; }
.talky-body .tgzr-mention { white-space: normal; }
.talky-body p { margin: 0 0 0.3em 0; }
"""


def ensure_css() -> None:
    client = ui.context.client
    if not getattr(client, "_talky_css", False):
        ui.add_css(CSS)
        client._talky_css = True  # type: ignore[attr-defined]


def excerpt(body: str | None, size: int = 120) -> str:
    """A body as one plain line: mentions as names, no markdown marks."""
    text = re.sub(r"[*_`#>]+", "", to_display(body or ""))
    return " ".join(text.split())[:size]


def body_markdown(body: str) -> str:
    """A body ready for :func:`render_mentions`: external images as links, ``@here`` bold."""
    body = _MD_IMAGE.sub(lambda m: f"[{m.group(1) or 'image'}]({m.group(2)})", body)
    return _HERE.sub("**@here**", body)


def ref(row: MessageRow) -> MessageRef:
    return MessageRef(
        id=row.id,
        entity_id=row.entity_id,
        author=row.author,
        mine=row.author == state.me,
        deleted=row.deleted,
        thread_root=row.thread_root,
    )


def _fetch_image(a: Attachment) -> str:
    """Blocking: the image as a data URL (from the org, once per process)."""
    if a.sha256 not in _images:
        data = session().get_blob(a.sha256)
        kind = a.content_type if a.content_type in IMAGE_TYPES else "application/octet-stream"
        _images[a.sha256] = f"data:{kind};base64,{base64.b64encode(data).decode()}"
    return _images[a.sha256]


def image(a: Attachment) -> None:
    """An attachment, loaded in the background; a click opens it large."""
    holder = ui.element("div").classes("talky-image").mark(f"talky-image-{a.sha256[:12]}")

    async def fill() -> None:
        try:
            src = await run.io_bound(_fetch_image, a)
        except Exception as e:  # noqa: BLE001 - erased, or no access any more
            with holder:
                ui.label(f"Image unavailable ({e.__class__.__name__})").classes("text-xs opacity-60")
            return
        with holder:
            img = ui.image(src).classes("max-w-[16rem] max-h-[12rem] rounded cursor-pointer")
            img.props("fit=contain")

            def large() -> None:
                with ui.dialog() as d, ui.card().classes("max-w-[90vw]"):
                    ui.image(src).classes("max-w-[85vw] max-h-[80vh]").props("fit=contain")
                d.open()

            img.on("click", large)

    ui.timer(0.01, fill, once=True)


def message(
    row: MessageRow,
    *,
    online: frozenset[str],
    on_react: Callable[[MessageRow, str], Any],
    on_quote: Callable[[str], Any],
    on_thread: Callable[[MessageRow], Any] | None,
    unread_line: bool = False,
) -> None:
    """One message of a timeline (``on_thread`` None: inside a thread)."""
    if unread_line:
        with ui.row().classes("w-full items-center gap-2 no-wrap").mark("talky-unread-line"):
            ui.separator().classes("grow min-w-0").props("color=negative")
            ui.label("New").classes("text-xs text-negative shrink-0")
    with ui.column().classes("w-full gap-0 talky-message").mark(f"talky-message-{row.id}") as box:
        box.props(f'id="talky-{row.id}"')
        with ui.row().classes("w-full items-center gap-1 no-wrap min-w-0"):
            dot = "bg-positive" if row.author in online else "bg-grey-5"
            ui.element("span").classes(f"inline-block w-2 h-2 rounded-full {dot}").mark(
                f"talky-presence-{row.author}"
            ).tooltip("Online" if row.author in online else "Offline")
            ui.label(row.author_name).classes("font-bold text-sm").mark("talky-author")
            when = row.posted_at.strftime("%d %b %H:%M")
            ui.label(when + (" (edited)" if row.edited_at else "")).classes("text-xs opacity-60")
            ui.space()
            if not row.deleted and message_context is not None:
                with ui.button(icon="more_horiz").props("flat dense round size=sm").mark(f"talky-menu-{row.id}"):
                    ActionMenu(message_context, item=ref(row))
        if row.reply_to is not None:
            quote = row.reply_to
            text = quote.excerpt if quote.excerpt is not None else "(message removed)"
            with (
                ui.row()
                .classes("w-full gap-1 no-wrap items-start pl-2 border-l-2 opacity-70 cursor-pointer text-xs")
                .on("click", lambda _e=None, q=quote.id: on_quote(q))
                .mark("talky-quote")
            ):
                ui.label(f"{quote.author_name}:").classes("font-bold")
                ui.label(excerpt(text)).classes("ellipsis min-w-0")
        if row.deleted:
            ui.label("This message was deleted.").classes("italic opacity-60 text-sm").mark("talky-deleted")
        elif row.body:
            render_mentions(body_markdown(row.body)).classes("w-full text-sm talky-body").mark("talky-body")
        if row.attachments and not row.deleted:
            with ui.row().classes("gap-2"):
                for a in row.attachments:
                    image(a)
        with ui.row().classes("gap-1 items-center"):
            for emoji, members in row.reactions.items():
                mine = state.me in members
                names = ", ".join(state.names.get(m, "someone") for m in members)
                chip = ui.chip(
                    f"{emoji} {len(members)}",
                    on_click=lambda _e=None, r=row, em=emoji: on_react(r, em),
                    color="primary" if mine else None,
                ).props("dense outline" if not mine else "dense")
                chip.tooltip(names).mark(f"talky-reaction-{emoji}")
            if on_thread is not None and row.thread_count:
                ui.button(
                    f"{row.thread_count} in thread",
                    icon="forum",
                    on_click=lambda _e=None, r=row: on_thread(r),
                ).props("flat dense no-caps size=sm").mark(f"talky-thread-{row.id}")


def reaction_menu(on_pick: Callable[[str], Any]) -> ui.menu:
    with ui.menu() as menu, ui.row().classes("p-1 gap-0"):
        for emoji in EMOJIS:
            ui.button(emoji, on_click=lambda _e=None, em=emoji: on_pick(em)).props("flat dense").mark(
                f"talky-emoji-{emoji}"
            )
    return menu
