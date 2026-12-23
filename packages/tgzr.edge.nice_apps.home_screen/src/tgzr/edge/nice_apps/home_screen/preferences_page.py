"""The home screen's preferences (``/apps/home_screen/preferences``): the grid
sizes and the screens (add, rename, recolor, reorder, delete)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from nicegui import events, ui
from tgzr.edge.nice_apps.home_screen import model
from tgzr.edge.nice_apps.home_screen.app import app, current_layout, home_screens, revert_layout, save_layout, state
from tgzr.edge.nice_apps.home_screen.model import PALETTE, HomeScreens, LayoutError


@app.page("/preferences", title="Preferences")
def preferences_page() -> None:
    ui.label("Home screen preferences").classes("text-2xl")
    ui.label("Kept for you in this org: saved on this machine, then synced to your other ones.").classes("opacity-70")
    doc: HomeScreens
    seen = state.revision

    def apply(change: Callable[..., HomeScreens], *args: Any, **kwargs: Any) -> bool:
        nonlocal doc, seen
        try:
            new = change(doc, *args, **kwargs)
        except LayoutError as e:
            with stable:
                ui.notify(str(e), type="warning")
            return False
        doc = new
        save_layout(new)
        seen = state.revision
        content.refresh()
        return True

    @ui.refreshable
    def content() -> None:
        nonlocal doc
        doc, error = current_layout()
        if error:
            ui.label(f"Your layout cannot be used: {error}").classes("text-negative").mark("home-preferences-invalid")

        ui.label("Grids").classes("text-lg mt-4")
        with ui.row().classes("items-end gap-4"):
            columns = (
                ui.number("Screen columns", value=doc.columns, min=1, max=24, step=1, precision=0)
                .classes("w-32")
                .mark("home-preferences-columns")
            )
            rows = (
                ui.number("Screen rows", value=doc.rows, min=1, max=16, step=1, precision=0)
                .classes("w-32")
                .mark("home-preferences-rows")
            )
            dock = (
                ui.number("Dock columns", value=doc.dock_columns, min=1, max=24, step=1, precision=0)
                .classes("w-32")
                .mark("home-preferences-dock")
            )
            ui.button(
                "Apply",
                on_click=lambda: apply(
                    model.resize_grids, int(columns.value or 1), int(rows.value or 1), int(dock.value or 1)
                ),
            ).mark("home-preferences-apply")

        ui.label("Appearance").classes("text-lg mt-4")
        ui.label(
            "Saved when you release a slider. Size scales the widgets' text and icons; a widget's background "
            "opacity leaves the widget itself opaque."
        ).classes("text-sm opacity-70")

        def slider(
            label: str, icon: str, value: float, low: int, high: int, step: int, mark: str, save: Callable[[float], Any]
        ) -> None:
            with ui.row().classes("items-center gap-4 no-wrap"):
                ui.icon(icon)
                ui.label(label).classes("w-48")
                s = ui.slider(min=low, max=high, step=step, value=value).props("label").classes("w-72").mark(mark)
                # "change": when the handle is released, not at every step of a drag.
                s.on("change", lambda e: save(float(e.args)))

        slider(
            "Size (%)",
            "format_size",
            doc.size,
            *model.SIZE_RANGE,
            10,
            "home-preferences-size",
            lambda v: apply(model.set_appearance, size=int(v)),
        )
        slider(
            "Widget background (%)",
            "opacity",
            round(doc.tile_opacity * 100),
            0,
            100,
            5,
            "home-preferences-opacity",
            lambda v: apply(model.set_appearance, tile_opacity=v / 100),
        )
        ui.switch(
            "Show the welcome message on the clock",
            value=doc.show_welcome,
            on_change=lambda e: apply(model.set_welcome, e.value),
        ).mark("home-preferences-welcome")
        ui.switch(
            "Show a tooltip on app shortcuts",
            value=doc.shortcut_tooltips,
            on_change=lambda e: apply(model.set_appearance, shortcut_tooltips=e.value),
        ).mark("home-preferences-shortcut-tooltips")
        ui.switch(
            "Dock in the theme's chrome color",
            value=doc.dock_chrome,
            on_change=lambda e: apply(model.set_appearance, dock_chrome=e.value),
        ).mark("home-preferences-dock-chrome")
        slider(
            "Dock background (%)",
            "opacity",
            round(doc.dock_opacity * 100),
            0,
            100,
            2,
            "home-preferences-dock-opacity",
            lambda v: apply(model.set_appearance, dock_opacity=v / 100),
        )
        slider(
            "Dock height (px)",
            "height",
            doc.dock_height,
            *model.DOCK_HEIGHT_RANGE,
            8,
            "home-preferences-dock-height",
            lambda v: apply(model.set_appearance, dock_height=int(v)),
        )

        ui.label("Screens").classes("text-lg mt-4")
        ui.label("Drag a screen by its handle to reorder.").classes("text-sm opacity-70")
        with ui.column().classes("gap-1") as screens:
            for s in doc.screens:
                with ui.row().classes("items-center gap-2 no-wrap").mark(f"home-preferences-screen-{s.id}"):
                    ui.icon("drag_indicator").classes("drag-handle cursor-move opacity-60")
                    with ui.button().props("flat round dense").mark(f"home-preferences-color-{s.id}"):
                        ui.icon("circle").style(f"color: {s.color}")
                        with ui.menu(), ui.row().classes("p-2 gap-1"):
                            for color in PALETTE:
                                ui.button(on_click=lambda c=color, s=s: apply(model.edit_screen, s.id, color=c)).props(
                                    "round dense unelevated"
                                ).style(f"background: {color} !important; width: 24px")
                            ui.color_picker(on_pick=lambda e, s=s: apply(model.edit_screen, s.id, color=e.color))
                    title = (
                        ui.input(value=s.title).props("dense").classes("w-64").mark(f"home-preferences-title-{s.id}")
                    )
                    title.on("keydown.enter", lambda _, s=s, t=title: rename(s.id, t.value))
                    title.on("blur", lambda _, s=s, t=title: rename(s.id, t.value))
                    ui.label(f"{len(s.placements)} widget(s)").classes("text-xs opacity-60 w-20")
                    ui.button(icon="delete", on_click=lambda s=s: delete(s.id)).props("flat round dense").mark(
                        f"home-preferences-delete-{s.id}"
                    ).set_enabled(len(doc.screens) > 1)
        screens.make_sortable(on_end=reorder, handle=".drag-handle")
        ui.button("Add screen", icon="add", on_click=lambda: apply(lambda d: model.add_screen(d)[0])).props(
            "flat"
        ).mark("home-preferences-add")

        ui.separator().classes("mt-4")
        own = home_screens.exists() if not error else True
        ui.button("Revert to default", icon="restart_alt", on_click=revert).props("flat").mark(
            "home-preferences-revert"
        ).set_enabled(own)

    def rename(screen_id: str, title: str) -> None:
        if doc.screen(screen_id).title != (title or "").strip():
            apply(model.edit_screen, screen_id, title=title or "")

    def reorder(e: events.SortableEventArguments) -> None:
        apply(model.move_screen, e.old_index, e.new_index)

    async def delete(screen_id: str) -> None:
        screen = doc.screen(screen_id)
        if screen.placements:
            with stable, ui.dialog() as dialog, ui.card():
                ui.label(f"Delete the screen {screen.title!r} and its {len(screen.placements)} widget(s)?")
                with ui.row().classes("w-full justify-end"):
                    ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
                    ui.button("Delete", color="negative", on_click=lambda: dialog.submit(True)).mark(
                        "home-preferences-delete-ok"
                    )
            confirmed = await dialog
            dialog.delete()
            if not confirmed:
                return
        apply(model.delete_screen, screen_id)

    def revert() -> None:
        nonlocal seen
        revert_layout()
        seen = state.revision
        content.refresh()
        with stable:
            ui.notify("Back to the default home screen", type="positive")

    def follow() -> None:  # changed in another window or on another machine
        nonlocal seen
        if state.revision != seen:
            seen = state.revision
            content.refresh()

    content()
    stable = ui.element("div")  # dialogs and notifications: a refresh deletes the element that opened them
    ui.timer(1.0, follow)
