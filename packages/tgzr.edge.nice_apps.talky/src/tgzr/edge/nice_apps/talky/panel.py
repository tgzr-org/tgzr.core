"""The right drawer's tab: the conversation an action opened, kept until another one is opened.

The header says where the conversation lives (an ancestor's: with an offer to start one on the
entity asked about), the timeline or a thread pane shows the messages, and the composer posts.
The panel is rendered again on every page; the composer keeps its text in the draft.
"""

from __future__ import annotations

from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_apps.talky import drafts, views
from tgzr.edge.nice_apps.talky.app import (
    ConversationRef,
    app,
    composer_context,
    mark_read,
    online,
    reload,
    say_typing,
    session,
    state,
    typing_names,
    watch_typing,
)
from tgzr.edge.nice_client.actions import ActionBar
from tgzr.edge.nice_client.mentions import org_suggest
from tgzr.libs.nice.controls.mentions import MentionInput, Suggestion
from tgzr.orgs.modules.talky import contract
from tgzr.orgs.modules.talky.contract import Attachment, MessageRow

HERE = Suggestion("group", "here", "here", icon="campaign", detail="Everyone following this conversation")
MAX_IMAGE_BYTES = 20 * 1024 * 1024


class TalkyInput(MentionInput):
    """A MentionInput that also offers ``@here`` (written as plain ``@here``, not a token)."""

    def choose(self, s: Suggestion) -> None:
        if s.id != HERE.id:
            super().choose(s)
            return
        value = self.area.value or ""
        start, caret = (self._typing[0], self._typing[1]) if self._typing else (len(value), len(value))
        self.area.value = value[:start] + "@here " + value[caret:]
        self._typing = None
        self.menu.close()
        self.area.run_method("focus")


def _apps_dir() -> Any:
    return app.context.runtime.apps_dir() if app.context is not None else None


def suggest_with_here(base: Any) -> Any:
    async def suggest(trigger: Any, text: str, group: str | None) -> list[Suggestion]:
        found = await base(trigger, text, group)
        info = state.info
        if trigger == "people" and group is None and info is not None and info.can_mention_here:
            if "here".startswith(text.lower()):
                found = [HERE, *found]
        return found

    return suggest


async def act(fn: Any, *args: Any, **kw: Any) -> bool:
    """Run an org call off the event loop; say what went wrong. True when it worked."""
    try:
        result = await run.io_bound(fn, *args, **kw)
    except Exception as e:  # noqa: BLE001 - said to the member
        ui.notify(f"Talky: {e}", type="negative")
        return False
    await run.io_bound(reload, getattr(result, "position", None) or None)
    return True


async def toggle_reaction(row: MessageRow, emoji: str) -> None:
    ref = contract.unreact if state.me in row.reactions.get(emoji, []) else contract.react
    await act(session().c, ref, {"emoji": emoji}, aggregate_id=row.id)


def scroll_to(message_id: str) -> None:
    ui.run_javascript(
        f"document.getElementById('talky-{message_id}')?.scrollIntoView({{behavior: 'smooth', block: 'center'}})"
    )


def open_thread(row: MessageRow) -> None:
    state.thread_root = row
    state.reply_to = None
    state.changed()

    async def load() -> None:
        await run.io_bound(reload)

    ui.timer(0.01, load, once=True)


def _first_unread(rows: list[MessageRow]) -> str | None:
    info = state.info
    if info is None or not info.unread:
        return None
    others = [r for r in rows if r.author != state.me]
    if info.read_until is None:
        return others[0].id if others else None
    until = info.read_until.replace(tzinfo=None)
    return next((r.id for r in others if r.posted_at.replace(tzinfo=None) > until), None)


@app.right_panel
def conversation_panel(tab: ui.tab, shown: Any, path: str) -> None:
    with tab:
        ui.badge(color="negative").mark("talky-tab-badge").bind_text_from(
            state, "version", backward=lambda _v: str(len(state.known_mentions)) if state.known_mentions else ""
        ).bind_visibility_from(state, "version", backward=lambda _v: bool(state.known_mentions))

    seen = state.version
    composer_for: str | None = state.target
    pending: list[Attachment] = []

    @ui.refreshable
    def header() -> None:
        info = state.info
        if state.error:
            ui.label(state.error).classes("text-negative text-sm").mark("talky-error")
        if info is None:
            with ui.column().classes("w-full items-center gap-1 opacity-70").mark("talky-nothing"):
                ui.icon("forum").classes("text-4xl")
                ui.label("No conversation open.")
                ui.label("Use “Talk about…” on an entity.").classes("text-xs")
            return
        asked = info.asked_entity_name or (state.asked.code if state.asked else info.asked_entity_id)
        with ui.row().classes("w-full items-center gap-1 no-wrap"):
            ui.icon("forum")
            if state.start_own or info.entity_id is None:
                ui.label(asked).classes("text-lg font-bold ellipsis").mark("talky-title")
            else:
                ui.label(info.entity_name or info.entity_id).classes("text-lg font-bold ellipsis").mark("talky-title")
            ui.space()
            if state.shown:
                level = info.level or "not following"
                with (
                    ui.button(icon="notifications" if info.level else "notifications_off")
                    .props("flat dense round")
                    .mark("talky-follow")
                ):
                    ui.tooltip(f"Notifications: {level}")
                    with ui.menu():
                        for value, label in (("all", "Every message"), ("mentions", "Mentions"), ("none", "Nothing")):
                            ui.menu_item(
                                label + (" ✓" if info.level == value else ""),
                                on_click=lambda _e=None, v=value: follow(v),
                            ).mark(f"talky-follow-{value}")
                        if info.level:
                            ui.menu_item("Unfollow", on_click=unfollow).mark("talky-unfollow")
        if info.is_ancestor and not state.start_own:
            with ui.row().classes("w-full items-center gap-1 text-xs opacity-80").mark("talky-ancestor"):
                ui.label(f"On {info.entity_name}. {asked} has none yet.")
                if info.can_create:
                    ui.button(f"Start one on {asked}", on_click=start_own).props("flat dense no-caps size=sm").mark(
                        "talky-start-own"
                    )
        elif state.start_own and info.entity_id:
            with ui.row().classes("w-full items-center gap-1 text-xs opacity-80"):
                ui.label("The first message starts this conversation.")
                ui.button(f"Back to {info.entity_name}", on_click=back_to_ancestor).props(
                    "flat dense no-caps size=sm"
                ).mark("talky-back-ancestor")
        elif info.entity_id is None:
            text = "No conversation yet: the first message starts it." if info.can_create else "No conversation yet."
            ui.label(text).classes("text-xs opacity-80").mark("talky-none-yet")

    @ui.refreshable
    def timeline() -> None:
        live = online()
        if state.thread_root is not None:
            root = state.thread_root
            with ui.row().classes("w-full items-center gap-1"):
                ui.button(icon="arrow_back", on_click=close_thread).props("flat dense round").mark("talky-thread-back")
                ui.label("Thread").classes("font-bold")
            with ui.scroll_area().classes("w-full grow talky-scroll").mark("talky-thread") as area:
                views.message(root, online=live, on_react=toggle_reaction, on_quote=scroll_to, on_thread=None)
                ui.separator()
                for row in state.thread_rows:
                    views.message(row, online=live, on_react=toggle_reaction, on_quote=scroll_to, on_thread=None)
            area.scroll_to(percent=1.0)
            return
        rows = state.rows
        if state.info is not None and state.shown and not rows:
            ui.label("No messages yet.").classes("opacity-60 text-sm").mark("talky-empty")
        first_unread = _first_unread(rows)
        if first_unread:
            ui.button(
                "Jump to first unread", icon="vertical_align_center", on_click=lambda: scroll_to(first_unread)
            ).props("flat dense no-caps size=sm").mark("talky-jump-unread")
        with ui.scroll_area().classes("w-full grow talky-scroll").mark("talky-timeline") as area:
            for row in rows:
                views.message(
                    row,
                    online=live,
                    on_react=toggle_reaction,
                    on_quote=scroll_to,
                    on_thread=open_thread,
                    unread_line=row.id == first_unread,
                )
        area.scroll_to(percent=1.0)

    @ui.refreshable
    def status() -> None:
        names = typing_names()
        text = ""
        if names:
            text = f"{names[0]} is typing…" if len(names) == 1 else f"{', '.join(names)} are typing…"
        ui.label(text).classes("text-xs opacity-60 h-4").mark("talky-typing")
        if state.reply_to is not None:
            quote = state.reply_to
            with ui.row().classes("w-full items-center gap-1 no-wrap text-xs border-l-2 pl-2").mark("talky-replying"):
                ui.label(f"Replying to {quote.author_name}:").classes("font-bold")
                ui.label(views.excerpt(quote.body, 80)).classes("ellipsis grow min-w-0")
                ui.button(icon="close", on_click=cancel_reply).props("flat dense round size=xs").mark(
                    "talky-reply-cancel"
                )
        if pending:
            with ui.row().classes("gap-1").mark("talky-pending"):
                for a in pending:
                    ui.chip(a.name or a.sha256[:8], icon="image", removable=True).on(
                        "remove", lambda _e=None, x=a: (pending.remove(x), status.refresh())
                    )

    @ui.refreshable
    def composer() -> None:
        info = state.info
        target = state.target
        if info is None or target is None:
            return
        can = info.can_post if not (state.start_own or info.entity_id is None) else info.can_create
        if not can:
            ui.label("You can read this conversation but not post in it.").classes("text-xs opacity-60").mark(
                "talky-read-only"
            )
            return
        box = TalkyInput(
            suggest_with_here(org_suggest(session())),
            placeholder="Message (markdown; @ people, # entities)",
            value=drafts.load(_apps_dir(), target),
            on_change=changed,
        ).mark("talky-input")
        box.area.props("autogrow outlined dense")
        box.area.on("keydown.enter.exact.prevent", lambda: send(box))
        with ui.row().classes("w-full items-center gap-1 no-wrap"):
            with ui.button(icon="mood").props("flat dense round").mark("talky-emoji"):
                views.reaction_menu(lambda em: box.area.set_value((box.area.value or "") + em))
            if info.attachments_enabled:
                upload = (
                    ui.upload(auto_upload=True, multiple=True, max_file_size=MAX_IMAGE_BYTES, on_upload=uploaded)
                    .props('accept="image/*" flat dense')
                    .classes("hidden")
                    .mark("talky-upload")
                )
                ui.button(icon="image", on_click=lambda: pick_images(upload)).props("flat dense round").mark(
                    "talky-attach"
                ).tooltip("Add images")
            ActionBar(composer_context, item=lambda: ConversationRef(target, info.asked_entity_id))
            ui.space()
            ui.button(icon="send", on_click=lambda: send(box)).props("flat dense round color=primary").mark(
                "talky-send"
            )

    def changed(text: str) -> None:
        if state.target:
            drafts.save(_apps_dir(), state.target, text)
        if text.strip():
            ui.timer(0.01, lambda: run.io_bound(say_typing), once=True)

    async def pick_images(upload: ui.upload) -> None:
        if not await app.require_agreement(contract.TERMS):
            return
        upload.run_method("pickFiles")

    async def uploaded(e: Any) -> None:
        target = state.target
        file = e.file
        kind = getattr(file, "content_type", "") or ""
        if not target or kind not in views.IMAGE_TYPES:
            ui.notify(f"{getattr(file, 'name', 'This file')} is not an image", type="warning")
            return
        data = await file.read()
        try:
            stored = await run.io_bound(
                session().put_blob, data, kind, purpose=contract.ATTACHMENTS_PURPOSE, obj=f"entity:{target}"
            )
        except Exception as ex:  # noqa: BLE001 - said to the member
            ui.notify(f"Talky: the image was not uploaded: {ex}", type="negative")
            return
        pending.append(
            Attachment(sha256=stored["sha256"], content_type=kind, size=len(data), name=getattr(file, "name", "")[:200])
        )
        status.refresh()

    async def send(box: TalkyInput) -> None:
        target = state.target
        info = state.info
        text = box.text.strip()
        if not target or info is None or not (text or pending):
            return
        if pending and not await app.require_agreement(contract.TERMS):
            return
        payload: dict[str, Any] = {"entity_id": target, "body": text, "attachments": [a.model_dump() for a in pending]}
        if state.reply_to is not None:
            payload["reply_to"] = state.reply_to.id
        if state.thread_root is not None:
            payload["thread_root"] = state.thread_root.id
        if info.is_ancestor and not state.start_own:
            payload["asked_entity_id"] = info.asked_entity_id
        if await act(session().c, contract.post, payload):
            box.set_text("")
            drafts.clear(_apps_dir(), target)
            pending.clear()
            state.reply_to = None
            if state.start_own:  # the conversation exists now: show it
                state.start_own = False
                await run.io_bound(reload)
            state.changed()

    async def follow(level: str) -> None:
        if state.shown:
            await act(session().c, contract.follow, {"entity_id": state.shown, "level": level})

    async def unfollow() -> None:
        if state.shown:
            await act(session().c, contract.unfollow, {"entity_id": state.shown})

    def start_own() -> None:
        state.start_own = True
        state.thread_root = None
        state.reply_to = None
        watch_typing()
        state.changed()

    def back_to_ancestor() -> None:
        state.start_own = False
        watch_typing()
        state.changed()

    def close_thread() -> None:
        state.thread_root = None
        state.thread_rows = []
        state.changed()

    def cancel_reply() -> None:
        state.reply_to = None
        state.changed()

    async def follow_state() -> None:
        nonlocal seen, composer_for
        typing_now = tuple(typing_names())
        if state.version == seen and typing_now == getattr(follow_state, "typing", ()):
            return
        follow_state.typing = typing_now  # type: ignore[attr-defined]
        if state.version != seen:
            seen = state.version
            header.refresh()
            timeline.refresh()
            if state.target != composer_for:
                composer_for = state.target
                pending.clear()
                composer.refresh()
            ui.timer(0.01, lambda: run.io_bound(mark_read), once=True)
        status.refresh()

    views.ensure_css()
    with ui.column().classes("w-full gap-1 no-wrap h-[calc(100vh-8.5rem)]").mark("talky-panel"):
        header()
        with ui.column().classes("w-full grow gap-1 no-wrap min-h-0"):
            timeline()
        status()
        composer()
    ui.timer(0.3, follow_state)
