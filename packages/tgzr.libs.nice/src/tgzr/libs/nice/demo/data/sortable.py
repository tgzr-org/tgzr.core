"""Demo of tgzr.libs.nice.data.sortable.Sortable."""

from __future__ import annotations

from nicegui import ui
from nicegui.events import SortableEventArguments
from tgzr.libs.nice.data.sortable import Sortable


def _texts(container: Sortable) -> list[str]:
    return [child.text for child in container]  # every child here is a text element


def _card(text: str) -> ui.label:
    return (
        ui.label(text)
        .classes("q-pa-sm rounded-borders bg-blue-100 dark:bg-blue-900 cursor-move")
        .style("min-width: 8rem")
    )


def demo() -> None:
    ui.label("Vertical list").classes("text-subtitle1")
    order = ui.label().classes("text-caption")

    def show_order(e: SortableEventArguments) -> None:
        order.text = f"{e.item.text}: {e.old_index} → {e.new_index}. Order: {', '.join(_texts(e.sender))}"

    with Sortable(on_change=show_order) as tasks:
        for text in ("Model", "Rig", "Animate", "Light", "Render"):
            _card(text)
    order.text = f"Order: {', '.join(_texts(tasks))}"

    ui.separator()
    ui.label("Wrapping row").classes("text-subtitle1")
    with Sortable(vertical=False, wrap=True).classes("w-full"):
        for i in range(1, 16):
            ui.chip(f"shot {i:03d}").classes("cursor-move")

    ui.separator()
    ui.label('Two lists sharing group="kanban"').classes("text-subtitle1")
    log = ui.label().classes("text-caption")

    def moved(e: SortableEventArguments) -> None:
        log.text = (
            f"{e.item.text} moved from {e.source.props['data-name']} to {e.target.props['data-name']}. "
            f"Todo: {', '.join(_texts(todo)) or '-'}. Done: {', '.join(_texts(done)) or '-'}"
        )

    with ui.row().classes("w-full no-wrap"):
        for name, items in (("Todo", ("Layout", "Blocking", "Spline")), ("Done", ("Storyboard",))):
            with ui.column().classes("col"):
                ui.label(name).classes("text-bold")
                with (
                    Sortable(group="kanban", on_change=moved)
                    .props(f"data-name={name}")
                    .classes("w-full q-pa-sm bg-gray-100 dark:bg-neutral-800 rounded-borders")
                    .style("min-height: 6rem") as column
                ):
                    for text in items:
                        _card(text)
            if name == "Todo":
                todo = column
            else:
                done = column

    ui.separator()
    ui.label("Playground").classes("text-subtitle1")
    with ui.row().classes("items-center"):
        vertical = ui.switch("vertical", value=False)
        wrap = ui.switch("wrap", value=True)
        align = ui.select(
            ["start", "center", "end", "stretch", "baseline"], label="align_items", clearable=True
        ).classes("w-40")
        enabled = ui.switch("enabled", value=True)
    with Sortable(vertical=False, wrap=True).classes(
        "w-full q-pa-sm bg-gray-100 dark:bg-neutral-800 rounded-borders"
    ) as playground:
        for i, height in enumerate((2, 4, 3, 5, 2, 3), start=1):
            _card(f"item {i}").style(f"height: {height}rem")
    vertical.on_value_change(lambda e: setattr(playground, "vertical", e.value))
    wrap.on_value_change(lambda e: setattr(playground, "wrap", e.value))
    align.on_value_change(lambda e: setattr(playground, "align_items", e.value))
    enabled.on_value_change(lambda e: playground.enable() if e.value else playground.disable())
