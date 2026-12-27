"""Talky's pages: ``/`` the member's conversations, ``/mentions`` their mentions,
``/preferences``, and ``/c/{entity_id}`` the large view of one conversation (the thread beside
the timeline).

The lists follow the org's events (:data:`~.app.inbox` moves); nothing is polled.
"""

from __future__ import annotations

import urllib.parse
from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_apps.talky import views
from tgzr.edge.nice_apps.talky.app import Conversation, app, current_preferences, inbox, preferences, session
from tgzr.edge.nice_apps.talky.view import conversation_view
from tgzr.edge.nice_client.context import EntityRef
from tgzr.orgs.modules.talky import contract
from tgzr.orgs.modules.talky.contract import ConversationRow, MentionRow

MODULES = ["talky"]
LEVEL_ICONS = {"all": "notifications_active", "mentions": "notifications", "none": "notifications_off"}


def message_url(entity_id: str, message_id: str | None = None, thread_root: str | None = None) -> str:
    """The large view of a conversation, on a message (in its thread when it has one)."""
    query = {k: v for k, v in (("m", message_id), ("t", thread_root)) if v}
    return app.url(f"/c/{entity_id}" + (f"?{urllib.parse.urlencode(query)}" if query else ""))


def _when(row_time: Any) -> str:
    return views.local(row_time).strftime("%d %b %H:%M") if row_time is not None else ""


def _tabs(current: str) -> None:
    with ui.row().classes("w-full items-center gap-2").mark("talky-tabs"):
        ui.icon("forum").classes("text-2xl")
        ui.label("Talky").classes("text-h6")
        ui.space()
        for path, label, mark in (
            ("/", "Conversations", "talky-tab-conversations"),
            ("/mentions", "Mentions", "talky-tab-mentions"),
        ):
            button = ui.button(label, on_click=lambda _e=None, p=path: ui.navigate.to(app.url(p))).props(
                "flat no-caps" if path != current else "unelevated no-caps color=primary"
            )
            button.mark(mark)
            if path == "/mentions":
                with button:
                    ui.badge(color="negative").props("floating").bind_text_from(
                        inbox, "version", backward=lambda _v: str(len(inbox.known_mentions))
                    ).bind_visibility_from(inbox, "version", backward=lambda _v: bool(inbox.known_mentions))


def _follow_inbox(load: Any, draw: Any) -> None:
    """Load now and again whenever the inbox moves; draw what was loaded."""
    seen = {"version": -1}

    async def follow() -> None:
        if inbox.version == seen["version"]:
            return
        seen["version"] = inbox.version
        try:
            found, error = await run.io_bound(load), ""
        except Exception as e:  # noqa: BLE001 - said in the page
            found, error = None, f"Talky cannot be read: {e}"
        draw(found, error)

    ui.timer(0.5, follow)
    ui.timer(0.01, follow, once=True)


@app.page("/", title="Conversations")
async def conversations_page() -> None:
    if not await app.modules_available(MODULES):
        return
    _tabs("/")
    body = ui.column().classes("w-full gap-0").mark("talky-conversations")

    def draw(rows: list[ConversationRow] | None, error: str) -> None:
        body.clear()
        with body:
            if error:
                ui.label(error).classes("text-negative").mark("talky-error")
                return
            if not rows:
                ui.label("You follow no conversation yet. Use “Talk about this” on an entity.").classes(
                    "opacity-60"
                ).mark("talky-conversations-empty")
                return
            with ui.list().props("separator").classes("w-full"):
                for row in rows:
                    with (
                        ui.item(on_click=lambda _e=None, r=row: ui.navigate.to(message_url(r.entity_id)))
                        .props("clickable")
                        .mark(f"talky-conversation-{row.entity_id}")
                    ):
                        with ui.item_section().props("avatar"):
                            ui.icon(row.entity_icon or "forum").mark(f"talky-conversation-icon-{row.entity_id}")
                        with ui.item_section():
                            ui.item_label(row.entity_name or row.entity_id).classes("font-bold" if row.unread else "")
                            about = " · ".join(t for t in (row.entity_type, _when(row.last_message_at)) if t)
                            ui.item_label(about).props("caption")
                        with ui.item_section().props("side"):
                            with ui.row().classes("gap-1 items-center"):
                                if row.unread_mentions:
                                    ui.badge(f"@{row.unread_mentions}", color="negative").mark(
                                        f"talky-conversation-mentions-{row.entity_id}"
                                    )
                                if row.unread:
                                    ui.badge(str(row.unread), color="primary").mark(
                                        f"talky-conversation-unread-{row.entity_id}"
                                    )
                                ui.icon(LEVEL_ICONS.get(row.level or "", "alternate_email")).classes("opacity-60")

    _follow_inbox(lambda: session().q(contract.conversations, {}), draw)


@app.page("/mentions", title="Mentions")
async def mentions_page() -> None:
    if not await app.modules_available(MODULES):
        return
    _tabs("/mentions")
    body = ui.column().classes("w-full gap-0").mark("talky-mentions")

    def draw(rows: list[MentionRow] | None, error: str) -> None:
        body.clear()
        with body:
            if error:
                ui.label(error).classes("text-negative").mark("talky-error")
                return
            if not rows:
                ui.label("Nobody mentioned you lately.").classes("opacity-60").mark("talky-mentions-empty")
                return
            with ui.list().props("separator").classes("w-full"):
                for row in rows:
                    m = row.message
                    url = message_url(m.entity_id, m.id, m.thread_root)
                    with (
                        ui.item(on_click=lambda _e=None, u=url: ui.navigate.to(u))
                        .props("clickable")
                        .mark(f"talky-mention-{m.id}")
                    ):
                        with ui.item_section().props("avatar"):
                            ui.icon("circle", color="negative" if row.unread else "grey-5").classes("text-xs")
                        with ui.item_section():
                            ui.item_label(f"{m.author_name} in {row.entity_name}").classes(
                                "font-bold" if row.unread else ""
                            )
                            ui.item_label(views.excerpt(m.body, 160)).props("caption")
                        with ui.item_section().props("side"):
                            ui.label(_when(m.posted_at)).classes("text-xs opacity-60")

    _follow_inbox(lambda: session().q(contract.mentions, {}), draw)


@app.page("/preferences", title="Preferences")
async def preferences_page() -> None:
    ui.label("Preferences").classes("text-2xl")
    ui.label("Kept for you in this org: saved on this machine, then synced to your other ones.").classes("opacity-70")

    def save(e: Any) -> None:
        preferences.save(current_preferences().model_copy(update={"hover_actions": bool(e.value)}))
        ui.notify("Preferences saved", type="positive")

    ui.switch("Show actions when hovering a message", value=current_preferences().hover_actions, on_change=save).mark(
        "talky-preferences-hover"
    )
    ui.label(
        "Quick reactions, reply and open thread, in a conversation's full view. The message's menu always has them."
    ).classes("opacity-70 text-sm")


@app.page("/c/{entity_id}", title="Conversation")
async def conversation_page(entity_id: str, m: str = "", t: str = "") -> None:
    """The large view: ``m`` a message to show, ``t`` the thread to open."""
    if not await app.modules_available(MODULES):
        return
    conv = Conversation()
    client = ui.context.client
    client.on_disconnect(conv.close)
    with ui.row().classes("w-full items-center gap-2"):
        ui.button(icon="arrow_back", on_click=lambda: ui.navigate.to(app.url("/"))).props("flat dense round").mark(
            "talky-back"
        )
        ui.label("Conversations").classes("text-sm opacity-70")
    await run.io_bound(conv.open, EntityRef(id=entity_id))
    if t:
        await run.io_bound(conv.open_thread, t)
    conversation_view(conv, wide=True, focus=m or None)
