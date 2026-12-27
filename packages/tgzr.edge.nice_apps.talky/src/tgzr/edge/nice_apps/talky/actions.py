"""Talky's actions (V3-D58): "Talk about this" on every entity item, and the message menu's items
(reply, thread, react, copy, edit, delete) in its own ``talky.message`` context."""

from __future__ import annotations

from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_apps.talky import views
from tgzr.edge.nice_apps.talky.app import (
    Conversation,
    ConversationRef,
    MessageRef,
    app,
    conversation_of,
    names,
    open_conversation,
    session,
)
from tgzr.edge.nice_client.actions import ActionCtx, ActionResult
from tgzr.edge.nice_client.context import EntityRef
from tgzr.orgs.modules.talky import contract
from tgzr.orgs.modules.talky.contract import MessageRow


@app.action(
    "talk_about",
    title="Talk about this",
    icon="forum",
    tooltip="Open this entity's conversation in the right drawer",
    contexts=[
        "entity_browser.entity_menu",
        "manage.entity_path",
        "manage.context",
        "native_apps.environment_user",
        "processes.entity",
        "messages.entity",
        "entity_collections.member_entity",
        "wishes.wish",
    ],  # every entity menu, not the entity browser's details pane
    item=EntityRef,
    selection="none",
    modules=["talky"],
    group="talky",
    order=200,
    when=lambda ctx: ctx.context.app != "talky",
)
async def talk_about(ctx: ActionCtx) -> ActionResult | None:
    await run.io_bound(open_conversation, ctx.item)
    if not app.show_right_panel():
        return ActionResult.notify("Talky: open the right drawer to see the conversation")
    return None


def _conv(ref: MessageRef) -> Conversation | None:
    return conversation_of(ref.id, ref.view)


def _row(ref: MessageRef) -> MessageRow | None:
    conv = _conv(ref)
    return conv.find(ref.id) if conv is not None else None


def _in_thread(ref: MessageRef) -> bool:
    """Whether the view showing the message has a thread open (it posts there)."""
    conv = _conv(ref)
    return conv is not None and conv.thread_root is not None


def _can_post(ref: MessageRef) -> bool | str:
    conv = _conv(ref)
    info = conv.info if conv is not None else None
    return True if info is not None and info.can_post else "You can read this conversation but not post in it"


def _can_moderate(ref: MessageRef) -> bool:
    conv = _conv(ref)
    return bool(conv is not None and conv.info is not None and conv.info.can_moderate)


async def _do(ref: MessageRef, fn: Any, *args: Any, **kw: Any) -> ActionResult | None:
    try:
        result = await run.io_bound(fn, *args, **kw)
    except Exception as e:  # noqa: BLE001 - said to the member
        return ActionResult.notify(f"Talky: {e}", type="negative")
    conv = _conv(ref)
    if conv is not None:
        await run.io_bound(conv.reload, getattr(result, "position", None) or None)
    return None


@app.action(
    "reply",
    title="Reply",
    icon="reply",
    contexts=["talky.message"],
    item=MessageRef,
    order=100,
    enabled=lambda ctx: _can_post(ctx.item),
)
async def reply(ctx: ActionCtx) -> None:
    conv = _conv(ctx.item)
    if conv is not None:
        conv.reply_to = conv.find(ctx.item.id)
        conv.changed()


@app.action(
    "thread",
    title="Open thread",
    icon="forum",
    contexts=["talky.message"],
    item=MessageRef,
    order=90,
    when=lambda ctx: ctx.item.thread_root is None and not _in_thread(ctx.item),
)
async def thread(ctx: ActionCtx) -> None:
    conv = _conv(ctx.item)
    if conv is not None:
        await run.io_bound(conv.open_thread, ctx.item.id)


@app.action(
    "react",
    title="React…",
    icon="add_reaction",
    contexts=["talky.message"],
    item=MessageRef,
    order=80,
    enabled=lambda ctx: _can_post(ctx.item),
)
async def react(ctx: ActionCtx) -> ActionResult | None:
    with ui.dialog() as dialog, ui.card().mark("talky-react-dialog"):
        with ui.row().classes("gap-0"):
            for emoji in views.EMOJIS:
                ui.button(emoji, on_click=lambda _e=None, em=emoji: dialog.submit(em)).props("flat").mark(
                    f"talky-react-{emoji}"
                )
    emoji = await dialog
    dialog.delete()
    if not emoji:
        return None
    conv, row = _conv(ctx.item), _row(ctx.item)
    me = conv.me if conv is not None else None
    ref = contract.unreact if row is not None and me in row.reactions.get(emoji, []) else contract.react
    return await _do(ctx.item, session().c, ref, {"emoji": emoji}, aggregate_id=ctx.item.id)


@app.action(
    "copy",
    title="Copy text",
    icon="content_copy",
    contexts=["talky.message"],
    item=MessageRef,
    order=60,
)
async def copy(ctx: ActionCtx) -> ActionResult | None:
    from tgzr.libs.nice.controls.mentions import to_display

    row = _row(ctx.item)
    if row is None or not row.body:
        return None
    ui.clipboard.write(to_display(row.body))
    return ActionResult.notify("Copied")


@app.action(
    "show_in_entity_browser",
    title="Show in Entity Browser",
    icon="view_column",
    contexts=["talky.conversation"],
    item=ConversationRef,
    when=lambda ctx: _entity_browser() is not None,
    tooltip="Open the Entity Browser on the entity this conversation is about",
)
async def show_in_entity_browser(ctx: ActionCtx) -> ActionResult:
    browser = _entity_browser()
    assert browser is not None
    return ActionResult.navigate(browser.url(f"/?entity={ctx.item.entity_id}"))


def _entity_browser() -> Any:
    """The Entity Browser app, when the client has it."""
    manager = app.context.manager if app.context is not None else None
    try:
        return manager.get_app("entity_browser") if manager is not None else None
    except LookupError:
        return None


@app.action(
    "copy_link",
    title="Copy link",
    icon="link",
    contexts=["talky.message"],
    item=MessageRef,
    order=55,
)
async def copy_link(ctx: ActionCtx) -> ActionResult | None:
    """A link to the message in the large view: paste it in a message or a note."""
    from tgzr.edge.nice_apps.talky.pages import message_url

    ui.clipboard.write(message_url(ctx.item.entity_id, ctx.item.id, ctx.item.thread_root))
    return ActionResult.notify("Link copied")


@app.action(
    "edit",
    title="Edit",
    icon="edit",
    contexts=["talky.message"],
    item=MessageRef,
    group="mine",
    order=40,
    when=lambda ctx: ctx.item.mine,
)
async def edit(ctx: ActionCtx) -> ActionResult | None:
    from tgzr.edge.nice_apps.talky.view import TalkyInput, suggest_with_here
    from tgzr.edge.nice_client.mentions import org_suggest

    conv, row = _conv(ctx.item), _row(ctx.item)
    if conv is None or row is None:
        return None
    with ui.dialog() as dialog, ui.card().classes("w-[36rem] max-w-full").mark("talky-edit-dialog"):
        box = TalkyInput(suggest_with_here(org_suggest(session()), conv), value=row.body or "").mark("talky-edit-input")
        with ui.row().classes("w-full justify-end"):
            ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
            ui.button("Save", on_click=lambda: dialog.submit(box.text)).props("color=primary").mark("talky-edit-save")
    text = await dialog
    dialog.delete()
    if not text or not str(text).strip() or text == row.body:
        return None
    return await _do(ctx.item, session().c, contract.edit, {"body": str(text)}, aggregate_id=ctx.item.id)


@app.action(
    "delete",
    title="Delete",
    icon="delete",
    contexts=["talky.message"],
    item=MessageRef,
    group="mine",
    order=30,
    when=lambda ctx: ctx.item.mine or _can_moderate(ctx.item),
)
async def delete(ctx: ActionCtx) -> ActionResult | None:
    whose = "this message" if ctx.item.mine else f"{names.get(ctx.item.author, 'this member')}'s message"
    with ui.dialog() as dialog, ui.card().mark("talky-delete-dialog"):
        ui.label(f"Delete {whose}? Its text and images are erased for everyone.")
        with ui.row().classes("w-full justify-end"):
            ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
            ui.button("Delete", on_click=lambda: dialog.submit(True)).props("color=negative").mark("talky-delete-ok")
    sure = await dialog
    dialog.delete()
    if not sure:
        return None
    return await _do(ctx.item, session().c, contract.delete, {}, aggregate_id=ctx.item.id)
