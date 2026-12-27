"""What other apps' places offer from here (V3-D58): boosting the author of a message."""

from __future__ import annotations

from typing import Any

from tgzr.edge.nice_apps.points.app import app
from tgzr.edge.nice_apps.points.dialogs import give_dialog
from tgzr.edge.nice_client.actions import ActionCtx


def _author(ctx: ActionCtx) -> Any:
    return getattr(ctx.item, "author", "")


@app.action(
    "boost",
    title="Boost",
    icon="rocket_launch",
    tooltip="Boost the author",
    contexts=["talky.message", "talky.message_hover"],
    modules=["points_client"],
    order=70,
    when=lambda ctx: bool(_author(ctx)) and not getattr(ctx.item, "mine", False),
)
async def boost(ctx: ActionCtx) -> None:
    await give_dialog(_author(ctx))
