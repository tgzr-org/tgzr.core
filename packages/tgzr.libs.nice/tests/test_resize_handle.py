"""``resize_handle``: the dragged width comes back to the server, clamped."""

from __future__ import annotations

from nicegui import ui
from nicegui.testing import User
from tgzr.libs.nice.layout.resize_handle import resize_handle


async def test_the_dragged_width_is_clamped_and_applied(simulate) -> None:
    widths: list[int] = []

    def root() -> None:
        with ui.element("div").classes("relative").style("width: 200px").mark("panel"):
            resize_handle(widths.append, edge="left", min_width=150, max_width=400).mark("handle")

    async with simulate(root) as user:
        await user.open("/")
        await check(user, widths)


async def check(user: User, widths: list[int]) -> None:
    [handle] = user.find(marker="handle").elements
    assert "left-0" in handle.classes and "cursor-col-resize" in handle.classes
    user.find(marker="handle").trigger("mousedown", args=320)  # the browser emits the final width
    user.find(marker="handle").trigger("mousedown", args=9000)
    user.find(marker="handle").trigger("mousedown", args=10)
    user.find(marker="handle").trigger("mousedown", args="not a width")
    assert widths == [320, 400, 150]
