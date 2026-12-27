"""How a message shows: author with a presence dot, markdown with mention chips, images, the
reply quote, reactions and the thread link; its menu is the ``talky.message`` context."""

from __future__ import annotations

import base64
import re
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_apps.talky.app import (
    Conversation,
    MessageRef,
    entity_context,
    hover_context,
    inbox,
    message_context,
    names,
    pictures,
    presence_of,
    session,
)
from tgzr.edge.nice_client.actions import ActionBar, ActionMenu, has_candidates
from tgzr.edge.nice_client.context import EntityRef
from tgzr.libs.nice.controls.file_preview import show_file_preview
from tgzr.libs.nice.controls.mentions import mentions, render_mentions, to_display
from tgzr.libs.nice.controls.person_avatar import person_avatar
from tgzr.orgs.contract.builtins.entities import PATH_SEPARATOR
from tgzr.orgs.modules.talky.contract import Attachment, MessageRow

EMOJIS = ["👍", "❤️", "😂", "🎉", "👀", "✅", "❌", "🙏", "🔥", "🤔"]
QUICK_EMOJIS = ["👍", "✅", "🙏", "❌"]  # one click away while a message is hovered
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
.talky-message { border-radius: 4px; }
.talky-message:hover { background: rgba(127, 127, 127, 0.08); }
.talky-message.talky-thread-open {
  background: color-mix(in srgb, var(--q-primary) 16%, transparent);
  box-shadow: inset 3px 0 0 var(--q-primary);
}
.talky-message .talky-hover { visibility: hidden; }
.talky-message:hover .talky-hover { visibility: visible; }
@keyframes talky-flash {
  from { background: color-mix(in srgb, var(--q-primary) 35%, transparent); }
  to { background: transparent; }
}
/* Other apps' actions among the quick buttons: their icon only. */
.talky-hover-actions .q-btn { padding: 0 6px; min-height: 0; }
.talky-hover-actions .q-btn::before { border: 0; }
.talky-hover-actions .q-btn__content > :not(.q-icon) { display: none; }
.talky-hover-actions .q-icon { margin: 0; font-size: 1.4em; }
.talky-flash { animation: talky-flash 1.6s ease-out; }
/* The composer: the buttons beside the message box when there is room, under it otherwise. */
.talky-composer { container-type: inline-size; width: 100%; }
.talky-composer-grid {
  display: grid; gap: 2px 4px; align-items: center;
  grid-template-columns: auto 1fr auto;
  grid-template-areas: "input input input" "left . right";
}
.talky-c-left { grid-area: left; display: flex; align-items: center; }
.talky-c-input { grid-area: input; min-width: 0; }
.talky-c-right { grid-area: right; display: flex; align-items: center; }
@container (min-width: 340px) {
  .talky-composer-grid { grid-template-areas: "left input right"; align-items: end; }
}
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


def ref(row: MessageRow, conv: Conversation) -> MessageRef:
    """The message as its menu's actions get it, naming the view that shows it."""
    return MessageRef(
        id=row.id,
        entity_id=row.entity_id,
        author=row.author,
        mine=row.author == conv.me,
        deleted=row.deleted,
        thread_root=row.thread_root,
        view=conv.key,
    )


def _fetch_image(a: Attachment) -> str:
    """Blocking: the image as a data URL (from the org, once per process)."""
    if a.sha256 not in _images:
        data = session().get_blob(a.sha256)
        kind = a.content_type if a.content_type in IMAGE_TYPES else "application/octet-stream"
        _images[a.sha256] = f"data:{kind};base64,{base64.b64encode(data).decode()}"
    return _images[a.sha256]


def _file_name(a: Attachment) -> str:
    """The attachment's name, or one made from its hash and type."""
    if a.name:
        return a.name
    ext = {"image/jpeg": "jpg", "image/svg+xml": "svg"}.get(a.content_type, a.content_type.rpartition("/")[2] or "bin")
    return f"image-{a.sha256[:12]}.{ext}"


# Called with (bytes, content type, file name, the preview's dialog) when the member saves an
# annotated copy of an image.
SaveAnnotated = Callable[[bytes, str, str, ui.dialog], Any]


def image(a: Attachment, *, save_annotated: SaveAnnotated | None = None, max_bytes: int | None = None) -> None:
    """An attachment, loaded in the background; a click opens it large. With
    ``save_annotated``, it can be annotated there (``max_bytes``: the largest copy)."""
    holder = ui.element("div").classes("talky-image").mark(f"talky-image-{a.sha256[:12]}")

    async def fill() -> None:
        try:
            src = await run.io_bound(_fetch_image, a)
        except Exception as e:  # noqa: BLE001 - erased, or no access any more
            with holder:
                ui.label(f"Image unavailable ({e.__class__.__name__})").classes("text-xs opacity-60")
            return
        with holder:
            # A plain <img>: its own size, capped. (ui.image fills its container's width,
            # which is 0 in a row: the picture was not shown.)
            img = ui.element("img").classes("max-w-64 max-h-48 rounded cursor-pointer object-contain")
            img.props["src"] = src

            def large() -> None:
                preview: dict[str, ui.dialog] = {}

                async def saved(data: bytes, kind: str, name: str) -> None:
                    if save_annotated is not None:
                        await save_annotated(data, kind, name, preview["dialog"])

                preview["dialog"] = show_file_preview(
                    src,
                    name=_file_name(a),
                    content_type=a.content_type,
                    on_save_annotated=saved if save_annotated is not None else None,
                    max_annotated_bytes=max_bytes,
                )

            img.on("click", large)

    ui.timer(0.01, fill, once=True)


GROUP_SECONDS = 60  # a member's messages closer than this show under one header
RECENT_HOURS = 24  # younger messages say "5 min ago" (the full date in a tooltip)


def local(when: datetime) -> datetime:
    return when.astimezone() if when.tzinfo is not None else when


def full_time(when: datetime) -> str:
    return local(when).strftime("%A %d %B %Y, %H:%M:%S")


def when_text(when: datetime, now: datetime | None = None) -> str:
    """``"just now"``, ``"5 min ago"``, ``"3 h ago"`` within a day; the date and time after."""
    when = local(when)
    now = now or datetime.now(when.tzinfo)
    seconds = (now - when).total_seconds()
    if seconds < RECENT_HOURS * 3600:
        if seconds < 60:
            return "just now"
        if seconds < 3600:
            return f"{int(seconds // 60)} min ago"
        return f"{int(seconds // 3600)} h ago"
    return when.strftime("%d %b %Y %H:%M" if when.year != now.year else "%d %b %H:%M")


def grouped(row: MessageRow, previous: MessageRow | None) -> bool:
    """Whether ``row`` shows under ``previous``'s header (same author, within a minute)."""
    if previous is None or previous.author != row.author:
        return False
    return 0 <= (row.posted_at - previous.posted_at).total_seconds() < GROUP_SECONDS


def avatar(member: str, name: str) -> None:
    """The member's initial on their color, with the presence dot."""
    with ui.element("div").classes("relative shrink-0").mark(f"talky-avatar-{member}"):
        person_avatar(member, name, picture=pictures.get(member))
        with ui.element("span").classes("absolute bottom-0 right-0"):
            presence_dot(member)


def mention_label(body: str | None, mention_id: str) -> str:
    """The name a mention token shows in ``body`` (``member:<id>`` -> ``Zoe``)."""
    return next((label for _kind, i, label in mentions(body or "") if i == mention_id), "")


def message(
    row: MessageRow,
    *,
    conv: Conversation,
    on_react: Callable[[MessageRow, str], Any],
    on_quote: Callable[[str], Any],
    on_thread: Callable[[MessageRow], Any] | None,
    on_reply: Callable[[MessageRow], Any] | None = None,
    quick: bool = False,
    highlight: bool = False,
    on_mention: Callable[[str, str], Any] | None = None,
    on_annotated: Callable[[MessageRow, bytes, str, str, ui.dialog], Any] | None = None,
    max_image_bytes: int | None = None,
    unread_line: bool = False,
    compact: bool = False,
    times: list[tuple[ui.label, datetime]] | None = None,
) -> None:
    """One message of a timeline (``on_thread`` None: inside a thread). ``quick``: with
    :func:`quick_buttons` while it is hovered. ``highlight``: its thread is open beside it. ``compact``: under the
    previous message's header (no avatar, name or time; the time shows on hover).
    ``on_reply`` None: the member may not post here (no quick reactions either).
    ``on_mention(member, name)``: the author's name or a member chip was clicked.
    ``on_annotated(row, data, content_type, name, preview)``: an annotated copy of one of its
    images was saved (None: its images cannot be annotated). ``times``
    collects the "5 min ago" labels the view keeps true."""
    on_open = on_thread if conv.thread_root is None else None  # already in a thread: no other one
    if unread_line:
        with ui.row().classes("w-full items-center gap-2 no-wrap").mark("talky-unread-line"):
            ui.separator().classes("grow min-w-0").props("color=negative")
            ui.label("New").classes("text-xs text-negative shrink-0")
    with (
        ui.row()
        .classes("group/message w-full gap-2 no-wrap items-start talky-message " + ("pt-0" if compact else "pt-2"))
        .mark(f"talky-message-{row.id}") as box
    ):
        box.props(f'id="talky-{row.id}"')
        if highlight:
            box.classes("talky-thread-open").mark(f"talky-message-{row.id} talky-highlighted")
        with ui.element("div").classes("w-8 shrink-0 flex justify-center"):
            if compact:
                ui.label(local(row.posted_at).strftime("%H:%M")).classes(
                    "text-[10px] opacity-60 talky-hover pt-1"
                ).mark("talky-hover-time").tooltip(full_time(row.posted_at))
            else:
                avatar(row.author, row.author_name)
        with ui.column().classes("grow gap-0 min-w-0 relative"):
            if compact:  # no header row: the menu floats in the corner, shown on hover
                header = ui.row().classes("absolute top-0 right-0 z-10 items-center gap-1 no-wrap")
            else:
                header = ui.row().classes("w-full items-center gap-1 no-wrap min-w-0")
            with header:
                if not compact:
                    name = ui.label(row.author_name).classes("font-bold text-sm").mark("talky-author")
                    if on_mention is not None:
                        name.classes("cursor-pointer hover:underline").on(
                            "click", lambda _e=None, r=row: on_mention(r.author, r.author_name)
                        )
                    when = ui.label(when_text(row.posted_at)).classes("text-xs opacity-60").mark("talky-when")
                    when.tooltip(full_time(row.posted_at))
                    if times is not None:
                        times.append((when, row.posted_at))
                if row.edited_at and not compact:
                    ui.label("(edited)").classes("text-xs opacity-60").tooltip(f"Edited {full_time(row.edited_at)}")
                if quick and not compact and not row.deleted:
                    # Beside the time when there is room; else over it, from the right (mr-auto is 0 then).
                    with ui.element("div").classes("flex flex-row-reverse flex-nowrap grow basis-0 min-w-0"):
                        quick_buttons(
                            row,
                            on_react=on_react,
                            on_reply=on_reply,
                            on_thread=on_open,
                            compact=False,
                            item=ref(row, conv),
                        )
                elif not compact:
                    ui.space()
                if not row.deleted and message_context is not None:
                    with (
                        ui.button(icon="more_horiz")
                        .props("flat dense round size=sm")
                        .classes("talky-hover" if compact else "")
                        .mark(f"talky-menu-{row.id}")
                    ):
                        ActionMenu(message_context, item=ref(row, conv))
            if quick and compact and not row.deleted:
                quick_buttons(
                    row, on_react=on_react, on_reply=on_reply, on_thread=on_open, compact=True, item=ref(row, conv)
                )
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
                holder = ui.element("span")  # holds an entity's menu (opened at its chip)

                def clicked(mention_id: str, body: str = row.body, holder: ui.element = holder) -> None:
                    if on_mention is not None and mention_id.startswith("member:"):
                        member = mention_id.removeprefix("member:")
                        on_mention(member, names.get(member) or mention_label(body, mention_id) or "someone")
                    elif mention_id.startswith("entity:"):
                        entity_menu(holder, text, mention_id.removeprefix("entity:"), mention_label(body, mention_id))

                text = render_mentions(body_markdown(row.body), on_click=clicked)
                text.classes("w-full text-sm talky-body").mark("talky-body")
            if row.edited_at and compact:
                ui.label("(edited)").classes("text-xs opacity-60").tooltip(f"Edited {full_time(row.edited_at)}")
            if row.attachments and not row.deleted:
                with ui.row().classes("gap-2"):
                    for a in row.attachments:
                        save = (
                            None if on_annotated is None else lambda d, k, n, dlg, r=row: on_annotated(r, d, k, n, dlg)
                        )
                        image(a, save_annotated=save, max_bytes=max_image_bytes)
            if row.reactions or (on_thread is not None and row.thread_count):
                with ui.row().classes("gap-1 items-center"):
                    for emoji, members in row.reactions.items():
                        mine = conv.me in members
                        who = ", ".join(names.get(m, "someone") for m in members)
                        chip = ui.chip(
                            f"{emoji} {len(members)}",
                            on_click=lambda _e=None, r=row, em=emoji: on_react(r, em),
                            color="primary" if mine else None,
                        ).props("dense outline" if not mine else "dense")
                        chip.tooltip(who).mark(f"talky-reaction-{emoji}")
                    if on_thread is not None and row.thread_count:
                        ui.button(
                            f"{row.thread_count} in thread",
                            icon="forum",
                            on_click=lambda _e=None, r=row: on_thread(r),
                        ).props("flat dense no-caps size=sm").mark(f"talky-thread-{row.id}")


def quick_buttons(
    row: MessageRow,
    *,
    on_react: Callable[[MessageRow, str], Any],
    on_reply: Callable[[MessageRow], Any] | None,
    on_thread: Callable[[MessageRow], Any] | None,
    compact: bool,
    item: MessageRef | None = None,
) -> None:
    """Shown while the message is hovered: a few reactions, reply and open thread (icons only), then
    what other apps offer for the message ``item`` (the ``talky.message_hover`` context).
    Plain ``title`` tooltips: a tooltip element per button of every message is a lot of them."""
    if on_reply is None and on_thread is None:
        return
    with (
        ui.element("div")
        .classes(
            # Always there, shown by the message's hover (its "group"): nothing is drawn or moved.
            "z-20 flex items-center flex-nowrap shrink-0 px-0.5 rounded shadow-md "
            "bg-neutral-50 dark:bg-neutral-800 opacity-0 pointer-events-none "
            "group-hover/message:opacity-100 group-hover/message:pointer-events-auto "
            # After the author and the time; without them, above the message's first line.
            + ("absolute left-0 -top-5" if compact else "-my-1 ml-2 mr-auto")
        )
        .mark(f"talky-quick-{row.id}")
    ):
        if on_reply is not None:
            for emoji in QUICK_EMOJIS:
                ui.button(emoji, on_click=lambda _e=None, em=emoji: on_react(row, em)).props(
                    f'flat dense size=sm title="React with {emoji}"'
                ).mark(f"talky-quick-{emoji}-{row.id}")
            ui.button(icon="reply", on_click=lambda: on_reply(row)).props(
                'flat dense size=sm title="Reply" aria-label="Reply"'
            ).mark(f"talky-quick-reply-{row.id}")
        if on_thread is not None:
            ui.button(icon="forum", on_click=lambda: on_thread(row)).props(
                'flat dense size=sm title="Open thread" aria-label="Open thread"'
            ).mark(f"talky-quick-thread-{row.id}")
        if item is not None and hover_context is not None and has_candidates(hover_context):
            ActionBar(hover_context, item=item).classes("talky-hover-actions flex-nowrap gap-0")


def entity_menu(holder: ui.element, body: ui.element, entity_id: str, path: str) -> None:
    """The actions of an entity named in a message (``talky.entity``), dropping from its chip:
    the menu's Quasar ``target`` is the chip in that message's body."""
    holder.clear()
    code = path.rsplit(PATH_SEPARATOR, 1)[-1] if path else ""
    chip = f'#{body.html_id} [data-mention="entity:{_SAFE_ID.sub("", entity_id)}"]'
    with holder:
        menu = ActionMenu(entity_context, item=EntityRef(id=entity_id, code=code, path=path))
        menu.props["target"] = chip
        menu.props["no-parent-event"] = True
        menu.mark(f"talky-entity-menu-{entity_id}")
    menu.open()


PRESENCE_COLORS = {"online": "#43a047", "focused": "#ffa000", "offline": "#9e9e9e"}  # green, amber, grey
PRESENCE_TEXT = {"online": "Online", "focused": "Focused", "offline": "Offline"}


def presence_dot(member: str) -> None:
    """A dot: green online, amber focused, grey offline (V3-D82). It follows by itself."""
    with ui.element("span").classes("inline-flex").mark(f"talky-presence-{member}"):
        for state, color in PRESENCE_COLORS.items():
            dot = ui.element("span").classes("inline-block w-2.5 h-2.5 rounded-full border")
            dot.style(f"background: {color}").props(f'data-presence="{state}"').tooltip(PRESENCE_TEXT[state])
            dot.bind_visibility_from(inbox, "presence", backward=lambda _v, st=state: presence_of(member) == st)


_SAFE_ID = re.compile(r"[^A-Za-z0-9_.:|@-]")


def presence_css(members: Iterable[str]) -> str:
    """Member chips' dots (``talky-chips``): grey, then green or amber for those seen (V3-D82)."""
    rules = [
        '.talky-chips .tgzr-mention[data-mention^="member:"]::before{content:"";display:inline-block;'
        "width:.5rem;height:.5rem;border-radius:9999px;margin-right:.25rem;vertical-align:middle;"
        f"background:{PRESENCE_COLORS['offline']}}}"
    ]
    for member in sorted(set(members)):
        state = presence_of(member)
        if state != "offline":
            safe = _SAFE_ID.sub("", member)
            rules.append(
                f'.talky-chips .tgzr-mention[data-mention="member:{safe}"]::before'
                f"{{background:{PRESENCE_COLORS[state]}}}"
            )
    return "<style>" + "".join(rules) + "</style>"


def reaction_menu(on_pick: Callable[[str], Any]) -> ui.menu:
    with ui.menu() as menu, ui.row().classes("p-1 gap-0"):
        for emoji in EMOJIS:
            ui.button(emoji, on_click=lambda _e=None, em=emoji: on_pick(em)).props("flat dense").mark(
                f"talky-emoji-{emoji}"
            )
    return menu
