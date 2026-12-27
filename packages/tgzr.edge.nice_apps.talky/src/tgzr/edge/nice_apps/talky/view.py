"""A conversation's view: the header, the timeline, the thread, who is typing, the composer.

The right panel shows it narrow (a thread replaces the timeline); the ``/c/{entity}`` page shows
it wide (the thread beside the timeline). The scroll areas stay while the view lives: the
messages in them are drawn again when they change, never when someone comes online (the
presence dots follow by themselves), and the view scrolls down only for a new last message.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

from nicegui import background_tasks, run, ui
from tgzr.edge.nice_apps.talky import drafts, views
from tgzr.edge.nice_apps.talky.app import (
    Conversation,
    ConversationRef,
    app,
    composer_context,
    conversation_context,
    current_preferences,
    session,
)
from tgzr.edge.nice_client.actions import ActionBar, ActionMenu
from tgzr.edge.nice_client.mentions import org_suggest
from tgzr.libs.nice.controls.blob_views import human_size
from tgzr.libs.nice.controls.mentions import MentionInput, Suggestion
from tgzr.libs.nice.layout.follow_bottom import FollowBottom
from tgzr.orgs.modules.talky import contract
from tgzr.orgs.modules.talky.contract import Attachment, MessageRow

HERE = Suggestion("group", "here", "here", icon="campaign", detail="Everyone following this conversation")
ASK_MODERATOR = "Ask a moderator to create the discussion."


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


def apps_dir() -> Any:
    return app.context.runtime.apps_dir() if app.context is not None else None


def with_presence(s: Suggestion) -> Suggestion:
    """A member's suggestion with their presence dot, as it is now (V3-D82)."""
    if s.kind != "member":
        return s
    state = views.presence_of(s.id.removeprefix("member:"))
    return replace(s, dot=views.PRESENCE_COLORS[state], dot_text=views.PRESENCE_TEXT[state])


def suggest_with_here(base: Any, conv: Conversation) -> Any:
    """The org's suggestions, members with their presence, and ``@here`` for who may use it."""

    async def suggest(trigger: Any, text: str, group: str | None) -> list[Suggestion]:
        found = [with_presence(s) for s in await base(trigger, text, group)]
        info = conv.info
        if trigger == "people" and group is None and info is not None and info.can_mention_here:
            if "here".startswith(text.lower()):
                found = [HERE, *found]
        return found

    return suggest


async def act(conv: Conversation, fn: Any, *args: Any, **kw: Any) -> bool:
    """Run an org call off the event loop, then read the conversation again (once the org has
    the change); say what went wrong. True when it worked."""
    try:
        result = await run.io_bound(fn, *args, **kw)
    except Exception as e:  # noqa: BLE001 - said to the member
        ui.notify(f"Talky: {e}", type="negative")
        return False
    await run.io_bound(conv.reload, getattr(result, "position", None) or None)
    return True


async def toggle_reaction(conv: Conversation, row: MessageRow, emoji: str) -> None:
    now = conv.find(row.id) or row  # the row drawn may be older than the last reload
    ref = contract.unreact if conv.me in now.reactions.get(emoji, []) else contract.react
    await act(conv, session().c, ref, {"emoji": emoji}, aggregate_id=row.id)


def scroll_to(message_id: str, *, flash: bool = False) -> None:
    """Show a message; ``flash``: highlight it briefly (the original of a clicked quote)."""
    again = (
        "e.classList.remove('talky-flash'); void e.offsetWidth; e.classList.add('talky-flash');"
        " e.addEventListener('animationend', () => e.classList.remove('talky-flash'), {once: true});"
        if flash
        else ""
    )
    ui.run_javascript(
        f"const e = document.getElementById('talky-{message_id}');"
        f" if (e) {{ e.scrollIntoView({{behavior: 'smooth', block: 'center'}}); {again} }}"
    )


def first_unread(conv: Conversation) -> str | None:
    info = conv.info
    if info is None or not info.unread:
        return None
    others = [r for r in conv.rows if r.author != conv.me]
    if info.read_until is None:
        return others[0].id if others else None
    until = info.read_until.replace(tzinfo=None)
    return next((r.id for r in others if r.posted_at.replace(tzinfo=None) > until), None)


def _signature(rows: list[MessageRow]) -> tuple[Any, ...]:
    return tuple(
        (r.id, r.edited_at, r.deleted, r.thread_count, tuple((e, tuple(m)) for e, m in r.reactions.items()))
        for r in rows
    )


MEMBER_TOKEN = re.compile(r"\(member:([^)\s]+)\)")


# The conversation's share (%) of a large view with a thread open, until the client restarts.
_split = {"value": 60.0}


def conversation_view(
    conv: Conversation, *, wide: bool = False, on_title: Any = None, focus: str | None = None
) -> None:
    """Draw ``conv`` here and follow it. ``focus``: a message id to scroll to, and highlight briefly, once it shows."""
    views.ensure_css()
    seen = conv.version
    composer_for: str | None = conv.target
    pending: list[Attachment] = []
    drawn: dict[str, Any] = {"main": None, "thread": None, "last": None, "typing": (), "mode": None, "root": None}
    want_focus = {"id": focus}
    times: dict[str, list[tuple[ui.label, Any]]] = {"main": [], "thread": []}  # "5 min ago" labels
    composer_box: dict[str, TalkyInput | None] = {"box": None}
    # Where dialogs opened from callbacks go (an annotated image is saved from inside the preview).
    dialogs = ui.element("div").mark("talky-dialogs")
    bottoms: dict[str, FollowBottom] = {}  # "main", "thread": keep each at its last message

    def jump(message_id: str, *, flash: bool = False) -> None:
        """Scroll to a message (not the bottom): stop following the bottom first."""
        for f in bottoms.values():
            f.release()
        scroll_to(message_id, flash=flash)

    @ui.refreshable
    def header() -> None:
        info = conv.info
        if conv.error:
            ui.label(conv.error).classes("text-negative text-sm").mark("talky-error")
        if info is None and conv.error:
            return
        if info is None:
            with ui.column().classes("w-full items-center gap-1 opacity-70").mark("talky-nothing"):
                ui.icon("forum").classes("text-4xl")
                ui.label("No conversation open.")
                ui.label("Use “Talk about this” on an entity.").classes("text-xs")
            return
        asked = conv.label_of(info.asked_entity_id) or info.asked_entity_name or info.asked_entity_id
        found = conv.label_of(info.entity_id) or info.entity_name or info.entity_id or ""
        code = conv.path_of(info.asked_entity_id if conv.start_own or info.entity_id is None else info.entity_id)
        title = asked if (conv.start_own or info.entity_id is None) else found
        about = ConversationRef(conv.target, info.asked_entity_id) if conv.target else None
        with ui.row().classes("w-full items-center gap-1 no-wrap min-w-0"):
            icon = ui.icon(info.entity_icon or "forum").classes("text-xl").mark("talky-title-icon")
            if info.entity_type:
                icon.tooltip(info.entity_type)
            ui.label(title).classes("text-lg font-bold ellipsis min-w-0").mark("talky-title").tooltip(
                f"{title} ({code})" if code and code != title else title
            )
            if about is not None:
                with ui.button(icon="expand_more").props("flat dense round size=sm").mark("talky-title-menu"):
                    ActionMenu(conversation_context, item=about)
            ui.space()
            if conv.shown and not wide:
                ui.button(icon="open_in_browser", on_click=lambda: ui.navigate.to(app.url(f"/c/{conv.shown}"))).props(
                    "flat dense round"
                ).mark("talky-open-large").tooltip("Open full view")
            if conv.shown:
                level = info.level or "not following"
                with (
                    ui.button(icon="notifications" if info.level else "notifications_off")
                    .props("flat dense round")
                    .mark("talky-follow")
                ):
                    ui.tooltip(f"Notifications: {level}")
                    with ui.menu():
                        for value, label in (
                            ("all", "Every message"),
                            ("mentions", "Mentions"),
                            ("none", "Just follow"),
                        ):
                            ui.menu_item(
                                label + (" ✓" if info.level == value else ""),
                                on_click=lambda _e=None, v=value: follow(v),
                            ).mark(f"talky-follow-{value}")
                        if info.level:
                            ui.menu_item("Unfollow", on_click=unfollow).mark("talky-unfollow")
        if on_title is not None:
            on_title(title)
        if info.is_ancestor and not conv.start_own:
            with ui.row().classes("w-full items-center gap-1 text-xs opacity-80").mark("talky-ancestor"):
                ui.label(f"⚠️ {asked} has no conversation yet.").tooltip(f"Showing {found}'s conversation")
                if info.can_create:
                    ui.button(f"Start one on {asked}", on_click=start_own).props("flat dense no-caps size=sm").mark(
                        "talky-start-own"
                    )
                else:
                    ui.label(ASK_MODERATOR).mark("talky-ask-moderator")
        elif conv.start_own and info.entity_id:
            with ui.row().classes("w-full items-center gap-1 text-xs opacity-80"):
                ui.label("The first message starts this conversation.")
                ui.button(f"Back to {found}", on_click=back_to_ancestor).props("flat dense no-caps size=sm").mark(
                    "talky-back-ancestor"
                )
        elif info.entity_id is None:
            text = (
                "No conversation yet: the first message starts it."
                if info.can_create
                else f"No conversation yet. {ASK_MODERATOR}"
            )
            ui.label(text).classes("text-xs opacity-80").mark("talky-none-yet")

    def quick_buttons_on() -> bool:  # not in the drawer: too narrow
        return wide and current_preferences().hover_actions

    def draw_message(
        row: MessageRow, *, in_thread: bool, unread_line: bool = False, compact: bool = False, where: str = "main"
    ) -> None:
        views.message(
            row,
            conv=conv,
            on_react=lambda r, em: toggle_reaction(conv, r, em),
            on_quote=lambda q: jump(q, flash=True),
            on_thread=None if in_thread else open_thread,
            on_reply=reply_to if can_post() else None,
            quick=quick_buttons_on(),
            highlight=wide and not in_thread and conv.thread_root is not None and conv.thread_root.id == row.id,
            on_mention=mention,
            on_annotated=post_annotated if can_attach() else None,
            max_image_bytes=conv.info.max_image_bytes if conv.info is not None else None,
            unread_line=unread_line,
            compact=compact,
            times=times[where],
        )

    @ui.refreshable
    def main_rows() -> None:
        rows = conv.rows
        times["main"] = []
        if conv.info is not None and conv.shown and not rows:
            ui.label("No messages yet.").classes("opacity-60 text-sm").mark("talky-empty")
        unread = first_unread(conv)
        previous = None
        for row in rows:
            line = row.id == unread
            draw_message(row, in_thread=False, unread_line=line, compact=not line and views.grouped(row, previous))
            previous = row

    @ui.refreshable
    def thread_rows() -> None:
        root = conv.thread_root
        times["thread"] = []
        if root is None:
            return
        draw_message(root, in_thread=True, where="thread")
        ui.separator()
        previous = None
        for row in conv.thread_rows:
            draw_message(row, in_thread=True, compact=views.grouped(row, previous), where="thread")
            previous = row

    def update_times() -> None:
        """Keep "5 min ago" true (only the labels whose text changes are sent)."""
        for found in times.values():
            for label, when in found:
                if not label.is_deleted:
                    text = views.when_text(when)
                    if label.text != text:
                        label.set_text(text)

    @ui.refreshable
    def unread_jump() -> None:
        unread = first_unread(conv)
        if unread and (wide or conv.thread_root is None):
            ui.button("Jump to first unread", icon="vertical_align_center", on_click=lambda: jump(unread)).props(
                "flat dense no-caps size=sm"
            ).mark("talky-jump-unread")

    @ui.refreshable
    def status() -> None:
        names_now = conv.typing_names()
        text = ""
        if names_now:
            text = f"{names_now[0]} is typing…" if len(names_now) == 1 else f"{', '.join(names_now)} are typing…"
        ui.label(text).classes("text-xs opacity-60 h-4").mark("talky-typing")
        if conv.reply_to is not None:
            quote = conv.reply_to
            with ui.row().classes("w-full items-start gap-1 no-wrap text-xs border-l-2 pl-1").mark("talky-replying"):
                ui.button(icon="close", on_click=cancel_reply).props("flat dense round size=xs").classes(
                    "shrink-0"
                ).mark("talky-reply-cancel")
                # The whole quote, wrapped; a very long one scrolls instead of filling the view.
                with ui.element("div").classes("grow min-w-0 max-h-32 overflow-y-auto pt-0.5 wrap-anywhere"):
                    ui.label(f"Replying to {quote.author_name}:").classes("font-bold inline mr-1")
                    ui.label(views.excerpt(quote.body, len(quote.body or ""))).classes("inline").mark(
                        "talky-reply-quote"
                    )
        if conv.thread_root is not None:
            ui.label("Posting in the thread").classes("text-xs opacity-60").mark("talky-posting-thread")
        if pending:
            with ui.row().classes("gap-1").mark("talky-pending"):
                for a in pending:
                    ui.chip(a.name or a.sha256[:8], icon="image", removable=True).on(
                        "remove", lambda _e=None, x=a: (pending.remove(x), status.refresh())
                    )

    @ui.refreshable
    def composer() -> None:
        info = conv.info
        target = conv.target
        if info is None or target is None:
            return
        can = info.can_post if not (conv.start_own or info.entity_id is None) else info.can_create
        if not can:
            ui.label("You can read this conversation but not post in it.").classes("text-xs opacity-60").mark(
                "talky-read-only"
            )
            return
        with ui.element("div").classes("talky-composer"), ui.element("div").classes("talky-composer-grid"):
            with ui.element("div").classes("talky-c-input"):
                box = TalkyInput(
                    suggest_with_here(org_suggest(session()), conv),
                    placeholder="Message (markdown; @ people, # entities)",
                    value=drafts.load(apps_dir(), target),
                    on_change=changed,
                ).mark("talky-input")
                box.area.props("autogrow outlined dense")
                box.area.on("keydown.enter.exact.prevent", lambda: send(box))
                composer_box["box"] = box
            with ui.element("div").classes("talky-c-left"):
                with ui.button(icon="mood").props("flat dense round").mark("talky-emoji"):
                    views.reaction_menu(lambda em: box.area.set_value((box.area.value or "") + em))
                if info.attachments_enabled:
                    upload = (
                        ui.upload(
                            auto_upload=True,
                            multiple=True,
                            max_file_size=info.max_image_bytes,  # the org's limit
                            on_upload=uploaded,
                            on_rejected=lambda: too_large(info.max_image_bytes),
                        )
                        .props('accept="image/*" flat dense')
                        .classes("hidden")
                        .mark("talky-upload")
                    )
                    ui.button(icon="image", on_click=lambda: pick_images(upload)).props("flat dense round").mark(
                        "talky-attach"
                    ).tooltip("Add images")
            with ui.element("div").classes("talky-c-right"):
                ActionBar(composer_context, item=lambda: ConversationRef(target, info.asked_entity_id))
                ui.button(icon="send", on_click=lambda: send(box)).props("flat dense round color=primary").mark(
                    "talky-send"
                )

    # -- what the member does ------------------------------------------------------------------

    def changed(text: str) -> None:
        if conv.target:
            drafts.save(apps_dir(), conv.target, text)
        if text.strip():
            background_tasks.create(run.io_bound(conv.say_typing), name="talky-typing")

    async def pick_images(upload: ui.upload) -> None:
        if not await app.require_agreement(contract.TERMS):
            return
        upload.run_method("pickFiles")

    def too_large(limit: int) -> None:
        ui.notify(f"Talky: images larger than {human_size(limit)} cannot be attached", type="warning")

    async def uploaded(e: Any) -> None:
        target = conv.target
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
        target = conv.target
        info = conv.info
        text = box.text.strip()
        if not target or info is None or not (text or pending):
            return
        if pending and not await app.require_agreement(contract.TERMS):
            return
        payload: dict[str, Any] = {"entity_id": target, "body": text, "attachments": [a.model_dump() for a in pending]}
        if conv.reply_to is not None:
            payload["reply_to"] = conv.reply_to.id
        if conv.thread_root is not None:
            payload["thread_root"] = conv.thread_root.id
        if info.is_ancestor and not conv.start_own:
            payload["asked_entity_id"] = info.asked_entity_id
        if await act(conv, session().c, contract.post, payload):
            box.set_text("")
            drafts.clear(apps_dir(), target)
            pending.clear()
            conv.reply_to = None
            await run.io_bound(conv.mark_read)
            if conv.start_own:  # the conversation exists now: show it
                conv.start_own = False
                await run.io_bound(conv.reload)
            conv.changed()

    async def follow(level: str) -> None:
        if conv.shown:
            await act(conv, session().c, contract.follow, {"entity_id": conv.shown, "level": level})

    async def unfollow() -> None:
        if conv.shown:
            await act(conv, session().c, contract.unfollow, {"entity_id": conv.shown})

    def start_own() -> None:
        """An empty timeline: the first message starts the asked entity's own conversation."""
        conv.start_own = True
        conv.rows = []
        conv.thread_root = None
        conv.thread_rows = []
        conv.reply_to = None
        conv.watch_typing()
        conv.changed()

    async def back_to_ancestor() -> None:
        conv.start_own = False
        conv.watch_typing()
        conv.changed()
        await run.io_bound(conv.reload)  # the ancestor's messages again

    def can_attach() -> bool:
        info = conv.info
        return info is not None and info.can_post and info.attachments_enabled

    async def post_annotated(row: MessageRow, data: bytes, kind: str, name: str, preview: ui.dialog) -> None:
        """An annotated copy of one of ``row``'s images: ask for a caption and where, then post it
        right away, as a reply or in the thread. The preview closes once it is posted."""
        in_thread = row.thread_root is not None  # threads have one level: stay in it
        places = (
            {"thread": "In the thread"}
            if in_thread
            else {"reply": "Reply in the conversation", "thread": "In the thread"}
        )
        with dialogs, ui.dialog() as dialog, ui.card().classes("w-[36rem] max-w-full").mark("talky-annotated-dialog"):
            ui.label(f"Post {name} ({human_size(len(data))})").classes("text-subtitle1")
            box = TalkyInput(suggest_with_here(org_suggest(session()), conv), placeholder="Caption (optional)").mark(
                "talky-annotated-caption"
            )
            where = (
                ui.toggle(places, value="thread" if in_thread else "reply")
                .props("no-caps")
                .mark("talky-annotated-where")
            )
            error = ui.label().classes("text-negative text-sm").mark("talky-annotated-error")
            error.visible = False
            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=dialog.close).props("flat")
                post = ui.button("Post").props("color=primary").mark("talky-annotated-post")

        async def do_post() -> None:
            if not await app.require_agreement(contract.TERMS):
                return
            info = conv.info
            payload: dict[str, Any] = {"entity_id": row.entity_id, "body": box.text.strip()}
            if where.value == "thread":
                payload["thread_root"] = row.thread_root or row.id
                if row.thread_root is not None:
                    payload["reply_to"] = row.id
            else:
                payload["reply_to"] = row.id
            if info is not None and info.is_ancestor and not conv.start_own:
                payload["asked_entity_id"] = info.asked_entity_id
            post.props("loading")
            try:
                stored = await run.io_bound(
                    session().put_blob, data, kind, purpose=contract.ATTACHMENTS_PURPOSE, obj=f"entity:{row.entity_id}"
                )
                payload["attachments"] = [
                    Attachment(sha256=stored["sha256"], content_type=kind, size=len(data), name=name[:200]).model_dump()
                ]
                result = await run.io_bound(session().c, contract.post, payload)
            except Exception as e:  # noqa: BLE001 - said to the member; the annotations stay
                error.text = f"Not posted: {e}"
                error.visible = True
                post.props(remove="loading")
                return
            dialog.close()
            preview.close()
            ui.notify("Talky: the annotated image is posted", type="positive")
            await run.io_bound(conv.reload, getattr(result, "position", None) or None)
            if where.value == "thread" and conv.thread_root is None:
                await open_thread(row)  # show where it went
            conv.changed()
            dialog.delete()  # last: this runs in its slot

        post.on_click(do_post)
        dialog.on("hide", dialog.delete)
        dialog.open()

    async def open_thread(row: MessageRow) -> None:
        conv.thread_root = row
        conv.reply_to = None
        conv.changed()
        await run.io_bound(conv.open_thread, row.id)

    def close_thread() -> None:
        conv.close_thread()

    def mention(member: str, name: str) -> None:
        """A name or a member chip was clicked: mention them in the message box."""
        box = composer_box["box"]
        if box is None or box.is_deleted:
            return
        value = box.area.value or ""
        if value and not value.endswith((" ", "\n")):
            box.area.value = value + " "
        box.choose(Suggestion("member", f"member:{member}", name))

    def can_post() -> bool:
        return conv.info is not None and conv.info.can_post

    def reply_to(row: MessageRow) -> None:
        conv.reply_to = row
        conv.changed()

    def cancel_reply() -> None:
        conv.reply_to = None
        conv.changed()

    # -- following the conversation --------------------------------------------------------------

    def chip_members() -> list[str]:
        rows = [*conv.rows, *conv.thread_rows]
        return [*{r.author for r in rows}, *(m for r in rows for m in MEMBER_TOKEN.findall(r.body or ""))]

    def follow_chips() -> None:
        css = views.presence_css(chip_members())
        if css != chips.content:
            chips.set_content(css)

    async def follow_state() -> None:
        nonlocal seen, composer_for
        follow_chips()
        typing_now = tuple(conv.typing_names())
        if conv.version == seen and typing_now == drawn["typing"]:
            return
        drawn["typing"] = typing_now
        if conv.version != seen:
            seen = conv.version
            header.refresh()
            redraw_rows()
            if conv.target != composer_for:
                composer_for = conv.target
                pending.clear()
                composer.refresh()
            if wide:  # the page is what the member looks at; the panel may be closed
                background_tasks.create(run.io_bound(conv.mark_read), name="talky-read")
        status.refresh()

    def redraw_rows() -> None:
        mode = "thread" if conv.thread_root is not None else "main"
        if mode != drawn["mode"]:
            drawn["mode"] = mode
            show_mode(mode)
        quick = quick_buttons_on()
        root = conv.thread_root.id if conv.thread_root else None
        # root: its message is highlighted, and "Open thread" is offered only without one
        sig_main = (can_post(), quick, root, _signature(conv.rows))
        sig_thread = (can_post(), quick, root, _signature(conv.thread_rows))
        if sig_main != drawn["main"]:
            drawn["main"] = sig_main
            main_rows.refresh()
            last = conv.rows[-1].id if conv.rows else None
            if last != drawn["last"]:
                drawn["last"] = last
                bottoms["main"].stick()  # a conversation opened, or a new last message
        if sig_thread != drawn["thread"]:
            drawn["thread"] = sig_thread
            thread_rows.refresh()
            bottoms["thread"].stick()
        if root != drawn["root"]:
            drawn["root"] = root
            if wide and root is not None and conv.find(root):  # show what the thread is about
                bottoms["main"].release()
                scroll_to(root)
        unread_jump.refresh()
        if want_focus["id"] and conv.find(want_focus["id"]):
            jump(want_focus["id"], flash=True)
            want_focus["id"] = None

    def resized(e: Any) -> None:
        if drawn["mode"] == "thread":
            _split["value"] = e.value

    def show_mode(mode: str) -> None:
        thread_box.set_visibility(mode == "thread")
        if split is None:  # the drawer: one at a time, the message box under both
            main_box.set_visibility(mode == "main")
            return
        split.props["limits"] = (25, 80) if mode == "thread" else (100, 100)
        split.value = _split["value"] if mode == "thread" else 100
        split.props(f'separator-class="{"" if mode == "thread" else "invisible"}"')
        bar.move(thread_box if mode == "thread" else main_box)

    height = "h-full" if not wide else "h-[calc(100vh-14rem)]"  # the panel fills the drawer's tab panel
    with ui.column().classes(f"w-full gap-1 no-wrap talky-chips {height}").mark("talky-view") as view_box:
        header()
        unread_jump()
        split: ui.splitter | None = None
        if wide:
            split = ui.splitter(value=100, limits=(100, 100), on_change=resized).classes("w-full grow min-h-0")
            split.mark("talky-split")
            main_slot, thread_slot = split.before, split.after
        else:
            main_slot = thread_slot = ui.row().classes("w-full grow gap-2 no-wrap min-h-0")
        with main_slot, ui.column().classes("w-full h-full gap-1 no-wrap min-w-0").mark("talky-main-side") as main_box:
            with ui.scroll_area().classes("w-full grow talky-scroll").mark("talky-timeline"):
                main_rows()
                bottoms["main"] = FollowBottom()
        with (
            thread_slot,
            ui.column()
            .classes("w-full h-full gap-1 no-wrap min-w-0 " + ("pl-2" if wide else ""))
            .mark("talky-thread-side") as thread_box,
        ):
            with ui.row().classes("w-full items-center gap-1"):
                ui.button(icon="close" if wide else "arrow_back", on_click=close_thread).props("flat dense round").mark(
                    "talky-thread-back"
                )
                ui.label("Thread").classes("font-bold")
            with ui.scroll_area().classes("w-full grow talky-scroll").mark("talky-thread"):
                thread_rows()
                bottoms["thread"] = FollowBottom()
        # The message box: in a large view it is on the side it posts to (``show_mode``).
        with ui.column().classes("w-full gap-1 no-wrap shrink-0").mark("talky-bar") as bar:
            status()
            composer()
    chips = ui.html(views.presence_css(chip_members()), sanitize=False).classes("hidden")  # our own CSS
    redraw_rows()
    ui.timer(0.3, follow_state)
    ui.timer(30, update_times)
    if wide:
        ui.timer(0.5, lambda: run.io_bound(conv.mark_read), once=True)  # what shows now is read
    else:  # the drawer may be closed: read once the member is in the panel
        view_box.on("mouseenter", lambda: run.io_bound(conv.mark_read))
        view_box.on("click", lambda: run.io_bound(conv.mark_read))
