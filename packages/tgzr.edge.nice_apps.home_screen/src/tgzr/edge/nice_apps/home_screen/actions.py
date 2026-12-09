"""Add to Home Screen (client API 3.3): one action for every widget an app offers for an item.

An app declares a widget with ``item=``, ``offered_in=`` and ``options_for=``; this action shows
in those action contexts, for those items, and adds the widget to the current screen (this
machine's last shown one), in its first free place, at its default size. Several widgets offered
for the same item: the user picks one. Neither app imports the other.
"""

from __future__ import annotations

from typing import Literal

from pydantic import create_model
from tgzr.edge.nice_apps.home_screen import model
from tgzr.edge.nice_apps.home_screen.app import app, current_layout, save_layout, state
from tgzr.edge.nice_client.actions import ActionCtx, ActionResult


def _offers(ctx: ActionCtx) -> list:
    return app.widget_offers(ctx.context.full_name, ctx.item) if ctx.item is not None else []


@app.action(
    "add_to_home_screen",
    title="Add to Home Screen",
    icon="add_to_home_screen",
    contexts=["*"],  # where a widget is offered (offered_in): the when below
    when=lambda ctx: bool(_offers(ctx)),
    tooltip="A tile for it on your current home screen",
)
async def add_to_home_screen(ctx: ActionCtx) -> ActionResult | None:
    offers = _offers(ctx)
    if not offers:
        return None
    widget_id, info = offers[0]
    if len(offers) > 1:
        titles = {info.title: (wid, info) for wid, info in offers}
        choice = create_model("Tile", tile=(Literal[tuple(titles)], next(iter(titles))))  # type: ignore[valid-type]
        answer = await ctx.ask(choice, title="Add to Home Screen", submit_label="Add")
        if answer is None:
            return None
        widget_id, info = titles[answer.tile]  # type: ignore[attr-defined]
    doc, error = current_layout()
    if error:
        return ActionResult.notify(f"The home screen cannot be changed: {error}", type="warning")
    ids = [s.id for s in doc.screens]
    screen = state.last_screen if state.last_screen in ids else ids[0]
    title = doc.grid_title(screen)
    span = info.size
    cell = model.first_free(doc, screen, span)
    if cell is None:
        return ActionResult.notify(f"No room on {title}: make room there first", type="warning")
    try:
        new, _ = model.place(
            doc,
            screen,
            widget_id,
            cell[0],
            cell[1],
            span,
            info.options_of(ctx.item),
            min_size=info.min_size,
            max_size=info.max_size,
        )
    except model.LayoutError as e:
        return ActionResult.notify(str(e), type="warning")
    save_layout(new)
    return ActionResult.notify(f"{info.title} added to {title}")
