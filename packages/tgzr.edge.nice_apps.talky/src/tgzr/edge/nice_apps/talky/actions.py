"""Talky's actions (V3-D58): "Talk about…" on every entity item, and the message menu's items
(reply, thread, react, copy, edit, delete) in its own ``talky.message`` context."""

from __future__ import annotations

from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_apps.talky import views
from tgzr.edge.nice_apps.talky.app import MessageRef, app, open_conversation, reload, session, state
from tgzr.edge.nice_client.actions import ActionCtx, ActionResult
from tgzr.edge.nice_client.context import EntityRef
from tgzr.orgs.modules.talky import contract
from tgzr.orgs.modules.talky.contract import MessageRow


@app.action(
    "talk_about",
    title="Talk about…",
    icon="forum",
    tooltip="Open this entity's conversation in the right drawer",
    contexts=["*"],
    item=EntityRef,
    selection="none",
    modules=["talky"],
    group="talky",
    order=50,
    when=lambda ctx: ctx.context.app != "talky",
)
async def talk_about(ctx: ActionCtx) -> ActionResult | None:
    await run.io_bound(open_conversation, ctx.item)
    if not app.show_right_panel():
        return ActionResult.notify("Talky: open the right drawer to see the conversation")
    return None


def _row(ref: MessageRef) -> MessageRow | None:
    return next((r for r in [*state.rows, *state.thread_rows] if r.id == ref.id), None)


def _can_post() -> bool | str:
    info = state.info
    return True if info is not None and info.can_post else "You can read this conversation but not post in it"


async def _do(fn: Any, *args: Any, **kw: Any) -> ActionResult | None:
    try:
        result = await run.io_bound(fn, *args, **kw)
    except Exception as e:  # noqa: BLE001 - said to the member
        return ActionResult.notify(f"Talky: {e}", type="negative")
    await run.io_bound(reload, getattr(result, "position", None) or None)
    state.changed()
    return None


@app.action(
    "reply",
    title="Reply",
    icon="reply",
    contexts=["talky.message"],
    item=MessageRef,
    order=100,
    enabled=lambda ctx: _can_post(),
)
async def reply(ctx: ActionCtx) -> None:
    state.reply_to = _row(ctx.item)
    state.changed()


@app.action(
    "thread",
    title="Open thread",
    icon="forum",
    contexts=["talky.message"],
    item=MessageRef,
    order=90,
    when=lambda ctx: ctx.item.thread_root is None and state.thread_root is None,
)
async def thread(ctx: ActionCtx) -> None:
    row = _row(ctx.item)
    if row is not None:
        state.thread_root = row
        state.reply_to = None
        await run.io_bound(reload)
        state.changed()


@app.action(
    "react",
    title="React…",
    icon="add_reaction",
    contexts=["talky.message"],
    item=MessageRef,
    order=80,
    enabled=lambda ctx: _can_post(),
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
    row = _row(ctx.item)
    ref = contract.unreact if row is not None and state.me in row.reactions.get(emoji, []) else contract.react
    return await _do(session().c, ref, {"emoji": emoji}, aggregate_id=ctx.item.id)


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
    from tgzr.edge.nice_apps.talky.panel import TalkyInput, suggest_with_here
    from tgzr.edge.nice_client.mentions import org_suggest

    row = _row(ctx.item)
    if row is None:
        return None
    with ui.dialog() as dialog, ui.card().classes("w-[36rem] max-w-full").mark("talky-edit-dialog"):
        box = TalkyInput(suggest_with_here(org_suggest(session())), value=row.body or "").mark("talky-edit-input")
        with ui.row().classes("w-full justify-end"):
            ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
            ui.button("Save", on_click=lambda: dialog.submit(box.text)).props("color=primary").mark("talky-edit-save")
    text = await dialog
    dialog.delete()
    if not text or not str(text).strip() or text == row.body:
        return None
    return await _do(session().c, contract.edit, {"body": str(text)}, aggregate_id=ctx.item.id)


@app.action(
    "delete",
    title="Delete",
    icon="delete",
    contexts=["talky.message"],
    item=MessageRef,
    group="mine",
    order=30,
    when=lambda ctx: ctx.item.mine or bool(state.info and state.info.can_moderate),
)
async def delete(ctx: ActionCtx) -> ActionResult | None:
    whose = "this message" if ctx.item.mine else f"{state.names.get(ctx.item.author, 'this member')}'s message"
    with ui.dialog() as dialog, ui.card().mark("talky-delete-dialog"):
        ui.label(f"Delete {whose}? Its text and images are erased for everyone.")
        with ui.row().classes("w-full justify-end"):
            ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
            ui.button("Delete", on_click=lambda: dialog.submit(True)).props("color=negative").mark("talky-delete-ok")
    sure = await dialog
    dialog.delete()
    if not sure:
        return None
    return await _do(session().c, contract.delete, {}, aggregate_id=ctx.item.id)
