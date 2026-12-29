"""Demo of tgzr.libs.nice.data.schematic_view.SchematicView."""

from __future__ import annotations

from typing import get_args

from nicegui import ui
from tgzr.libs.nice.data.schematic_view import (
    ConnectEventArguments,
    NoPanElem,
    Port,
    SchematicView,
    WireStyle,
)

_STEPS = [["Model", "Textures"], ["Rig", "Shading"], ["Animation", "Lighting"], ["Render"]]
_LINKS = [
    ("Model", "Rig"),
    ("Model", "Shading"),
    ("Textures", "Shading"),
    ("Rig", "Animation"),
    ("Shading", "Lighting"),
    ("Animation", "Render"),
    ("Lighting", "Render"),
]
_COLORS = {"Model": "primary", "Textures": "secondary", "Shading": "secondary", "Render": "positive"}


def _node(name: str) -> None:
    color = _COLORS.get(name, "primary")

    def fold() -> None:
        details.set_visibility(port.toggle_open())

    with ui.card().tight().classes("q-pa-sm").props("data-node").mark(f"node-{name}"):
        with ui.row(wrap=False, align_items="center").classes("gap-1"):
            port = Port(f"{name}.in", color=color, on_click=fold).mark(f"in-{name}")
            ui.button(name, on_click=lambda: ui.notify(name)).props("flat dense no-caps")
            Port(f"{name}.out", color=color)
        with ui.column().classes("gap-1") as details:
            ui.input("Note").props("dense")
            with NoPanElem().classes("w-full overflow-auto").style("max-height: 5rem"):
                for i in range(1, 9):
                    ui.label(f"{name} v{i:03d}").classes("text-caption")
        details.set_visibility(False)


def demo() -> None:
    def join(e: ConnectEventArguments) -> None:
        if e.to_port is None:
            ui.notify(f"Dropped at {e.x:.0f}, {e.y:.0f}: a new node could go there")
            return
        source, target = (e.from_port, e.to_port) if e.from_port.endswith(".out") else (e.to_port, e.from_port)
        view.add_wire(source, target, style=style.value or "hbezier")

    ui.label(
        "Drag to pan, wheel or pinch to zoom, click a port to open it, drag it to another to join them, click a wire to remove it."
    ).classes("text-caption")
    with ui.element("div").classes("w-full rounded-borders").style("height: 26rem; border: 1px solid #8884"):
        view = SchematicView(
            fit=True,
            grid=True,
            on_zoom=lambda e: percent.set_text(f"{e.value:.0f} %"),
            on_connect=join,
            can_connect=lambda a, b: a.split(".")[1] != b.split(".")[1],  # an input with an output
            on_wire_click=lambda e: view.remove_wire(e.wire.from_port, e.wire.to_port),
        )
        with view.viewport, ui.row(wrap=False, align_items="center").classes("gap-16"):
            for names in _STEPS:
                with ui.column(align_items="center").classes("gap-8"):
                    for name in names:
                        _node(name)
        with view.hud("top-left"):
            style = ui.select(list(get_args(WireStyle)), value="hbezier").props("dense borderless").classes("q-px-sm")
        with view.hud("top-right"), ui.row(wrap=False, align_items="center").classes("gap-0 q-pa-xs"):
            percent = ui.label("100 %").classes("text-caption")
            for icon, act, tip in (
                ("remove", view.zoom_out, "Zoom out"),
                ("add", view.zoom_in, "Zoom in"),
                ("fit_screen", view.zoom_to_fit, "Zoom to fit"),
                ("crop_free", view.zoom_reset, "100 %"),
                ("grid_4x4", lambda: setattr(view, "grid", not view.grid), "Show the grid"),
            ):
                ui.button(icon=icon, on_click=lambda act=act: act()).props("flat dense round size=sm").tooltip(tip)

    def restyle() -> None:
        for wire in view.wires:
            view.add_wire(wire.from_port, wire.to_port, style=style.value or "hbezier")

    style.on_value_change(restyle)
    for a, b in _LINKS:
        view.add_wire(f"{a}.out", f"{b}.in")
