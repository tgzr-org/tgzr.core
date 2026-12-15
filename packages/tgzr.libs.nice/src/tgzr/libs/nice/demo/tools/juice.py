"""Demo of tgzr.libs.nice.tools.juice."""

from __future__ import annotations

from nicegui import ui
from tgzr.libs.nice.tools.juice import juice


def demo() -> None:
    fx = juice()
    ui.label("Click a tile or a button. The tiles are the wave's targets (data-demo-tile).").classes("text-caption")
    with ui.row().classes("gap-3"):
        tiles = []
        for name in ("Model", "Rig", "Animate", "Light", "Render", "Comp"):
            tile = (
                ui.card()
                .classes("w-28 h-20 items-center justify-center cursor-pointer")
                .props("data-demo-tile")
                .mark(f"juice-tile-{name}")
            )
            with tile:
                ui.label(name)
            tile.on("click", lambda _, t=tile: (fx.squash(t), fx.wave(t, "[data-demo-tile]"), fx.fireworks()))
            tiles.append(tile)
    with ui.row().classes("gap-2 items-center"):
        ui.button("Fireworks", on_click=lambda: fx.fireworks()).mark("juice-fireworks")
        ui.button("Party poppers", on_click=fx.poppers).mark("juice-poppers")
        ui.button("Wave from the first tile", on_click=lambda: fx.wave(tiles[0], "[data-demo-tile]")).mark("juice-wave")
        ui.switch(
            "Reduced motion",
            value=False,
            on_change=lambda e: setattr(fx, "reduced", True if e.value else None),
        ).mark("juice-reduced")
    ui.separator()
    ui.label("Small effects for a tick").classes("text-subtitle1")
    for kind in ("sparks", "stars", "popper"):
        with ui.row().classes("items-center gap-3") as row:
            box = ui.checkbox(f"Burst: {kind}").mark(f"juice-check-{kind}")

            def ticked(e, box=box, row=row, kind=kind) -> None:
                if e.value:
                    fx.bounce(box)
                    fx.hop(row, 0.6)
                    fx.burst(box, kind)

            box.on_value_change(ticked)
