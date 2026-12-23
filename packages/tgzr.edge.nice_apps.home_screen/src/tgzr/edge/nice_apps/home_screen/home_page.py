"""The home page (the client's ``/``): the dock, the screen dots and the
visible screen, in normal or edit mode.

* **Normal mode**: the widgets get every event. A right click (or a long tap)
  on free space opens a menu with "Edit home screen"; so does the header's ⋮
  menu. Swipes and the left/right arrow keys switch screens.
* **Edit mode** (per window, never saved): free cells show "+" (add a widget),
  each widget is covered by an overlay that takes the events (drag it, or its
  menu: Edit, Move to…, Delete), and a toolbar offers Add screen, Undo and Done
  (or Esc).

Every change goes through :mod:`.model`, which refuses what does not fit, and
saves the whole layout.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from nicegui import events, ui
from pydantic import ValidationError
from tgzr.edge.nice_apps.home_screen import model
from tgzr.edge.nice_apps.home_screen.app import (
    SHORTCUT,
    app,
    current_layout,
    launchable_apps,
    revert_layout,
    save_layout,
    state,
)
from tgzr.edge.nice_apps.home_screen.help import help_dialog
from tgzr.edge.nice_apps.home_screen.model import DOCK, HomeScreens, LayoutError, Placement
from tgzr.edge.nice_client.apps import WidgetInfo, WidgetNotFound
from tgzr.libs.nice.controls.pydantic_ui import PydanticForm

log = logging.getLogger("tgzr.edge.nice_apps.home_screen")

CSS = """
.home-area { height: calc(100dvh - 8.5rem); overflow: hidden; }  /* home_grid.js fits it to the window */
.home-swipe-area { touch-action: pan-y; }
.home-welcome-pulse { position: absolute; inset: 2px; border-radius: inherit; pointer-events: none;
  border: 2px solid var(--q-primary); animation: home-welcome-pulse 1.8s ease-out infinite; }
@keyframes home-welcome-pulse { from { opacity: .9; transform: scale(1); } to { opacity: 0; transform: scale(1.08); } }
@media (prefers-reduced-motion: reduce) { .home-welcome-pulse { animation: none; opacity: .6; } }
.home-editing [data-tile] { touch-action: none; }
.home-cell-edit { border: 1px dashed currentColor; border-radius: 8px; opacity: .35; cursor: pointer;
                  display: flex; align-items: center; justify-content: center; }
.home-cell-edit:hover { opacity: .8; }
.home-drop-ok, .home-drop-bad { border-radius: 8px; pointer-events: none; z-index: 20; }
.home-drop-ok { background: rgba(76, 175, 80, .4); }
.home-drop-bad { background: rgba(244, 67, 54, .4); }
.home-tile-content[inert] { pointer-events: none; user-select: none; }
@keyframes home-from-right { from { transform: translateX(25%); opacity: 0; } to { transform: none; opacity: 1; } }
@keyframes home-from-left { from { transform: translateX(-25%); opacity: 0; } to { transform: none; opacity: 1; } }
.home-slide-next { animation: home-from-right .2s ease-out; }
.home-slide-prev { animation: home-from-left .2s ease-out; }
@keyframes home-dot-grow {
  0% { width: 12px; transform: translateY(0); }
  45% { width: 38px; transform: translateY(-4px); }
  70% { width: 28px; transform: translateY(1px); }
  85% { width: 34px; transform: translateY(0); }
  100% { width: 32px; }
}
@keyframes home-dot-shrink { from { width: 32px; } to { width: 12px; } }
.home-dot-grow { animation: home-dot-grow .45s ease-out; }
.home-dot-shrink { animation: home-dot-shrink .2s ease-in; }
.home-tile-bg { position: absolute; inset: 0; }
.home-tile-content { position: relative; }
"""

# The home page shown in each window (client id -> page), for the header menu.
pages: dict[str, HomePage] = {}


class HomeArea(ui.element, component="home_grid.js"):
    """The dock and the visible screen: gestures (drag, swipe, keys) in the browser."""

    def __init__(self, editing: bool, grids: dict[str, dict[str, Any]]) -> None:
        super().__init__()
        self._props["editing"] = editing
        self._props["grids"] = grids


def _limits(widget_id: str) -> dict[str, Any]:
    """The min and max sizes of a widget (none for a missing one)."""
    try:
        info = app.widget_info(widget_id)
    except WidgetNotFound:
        return {}
    return {"min_size": info.min_size, "max_size": info.max_size}


def _span_style(p: Placement) -> str:
    return f"grid-column: {p.col + 1} / span {p.col_span}; grid-row: {p.row + 1} / span {p.row_span};"


def _with_icons(select: ui.select, icons: list[str]) -> None:
    """Show an icon before each option of ``select`` and before the chosen one.
    NiceGUI sends the options as their indices: ``icons`` is in the options' order."""
    table = json.dumps(icons).replace('"', "'")
    icon = f'<q-icon :name="{table}[props.opt.value]" size="sm" />'
    select.add_slot(
        "option",
        f"""
        <q-item v-bind="props.itemProps">
            <q-item-section avatar>{icon}</q-item-section>
            <q-item-section><q-item-label>{{{{ props.opt.label }}}}</q-item-label></q-item-section>
        </q-item>""",
    )
    select.add_slot(
        "selected-item",
        f"""
        <div class="row items-center no-wrap q-gutter-sm">{icon}<span>{{{{ props.opt.label }}}}</span></div>""",
    )


def _placeholder(icon: str, text: str, mark: str) -> None:
    with ui.column().classes("w-full h-full items-center justify-center gap-1 p-1 opacity-60").mark(mark):
        ui.icon(icon).classes("text-2xl text-negative")
        ui.label(text).classes("text-xs text-center break-all")


class HomePage:
    def __init__(self) -> None:
        self.client = ui.context.client
        self.editing = self.client.id in state.pending_edit
        state.pending_edit.discard(self.client.id)
        self.undo_doc: HomeScreens | None = None
        self.slide = 0  # the direction of the last screen switch, for the animations
        self.previous_screen: str | None = None
        self.seen = state.revision
        self.doc, self.error = current_layout()
        self.screen_id = self._valid_screen(state.last_screen)
        pages[self.client.id] = self
        client_id = self.client.id
        self.client.on_delete(lambda: pages.pop(client_id, None))
        ui.add_css(CSS)
        self.root = ui.column().classes("w-full gap-0")
        with self.root:
            self.body()
            # Dialogs live here: a refresh of the body would delete them with the tile that opened them.
            self.dialogs = ui.element("div")
        ui.timer(1.0, self.follow)

    def notify(self, message: str, **kwargs: Any) -> None:
        """``ui.notify`` from a stable place: the element that triggered it may be gone with a refresh."""
        with self.dialogs:
            ui.notify(message, **kwargs)

    @property
    def alive(self) -> bool:
        return not self.root.is_deleted

    def _valid_screen(self, screen_id: str | None) -> str:
        ids = [s.id for s in self.doc.screens]
        return screen_id if screen_id in ids else ids[0]

    # -- building ---------------------------------------------------------------------

    @ui.refreshable_method
    def body(self) -> None:
        if self.error:
            with ui.row().classes("w-full items-center gap-2 p-2 rounded bg-negative text-white").mark("home-invalid"):
                ui.label(f"Your home screen's layout cannot be used, the default one is shown: {self.error}")
                ui.button("Revert to default", on_click=self.revert).props("flat color=white").mark("home-revert")
        if self.editing:
            self.toolbar()
        grids = {DOCK: self._grid_info(DOCK), self.screen_id: self._grid_info(self.screen_id)}
        area = HomeArea(self.editing, grids).classes("home-area w-full flex flex-col gap-2").mark("home-area")
        if self.editing:
            area.classes("home-editing")
        area.on("tile_drop", self.on_drop)
        area.on("swipe", self.on_swipe)
        area.on("escape", lambda: self.set_editing(False))
        with area:
            self.dock()
            self.dots()
            screen_grid = self.grid(self.screen_id, "flex-1 min-h-0 home-swipe-area")
            screen_grid.props("data-swipe-area")
            if self.slide:
                screen_grid.classes("home-slide-next" if self.slide > 0 else "home-slide-prev")
                self.slide = 0

    def dock(self) -> None:
        """The dock: its background is a layer under the grid (its opacity leaves
        the widgets opaque): grey, or the theme's chrome (class ``tgzr-chrome``,
        pattern included). ``rounded-borders`` follows the theme's radius."""
        with ui.element("div").classes("relative shrink-0").style(f"height: {self.doc.dock_height}px;"):
            background = (
                ui.element("div")
                .classes("absolute inset-0 rounded-borders")
                .style(f"opacity: {self.doc.dock_opacity};")
                .mark("home-dock-background")
            )
            if self.doc.dock_chrome:
                background.classes("tgzr-chrome")
            else:
                background.style("background: rgb(127, 127, 127);")
            self.grid(DOCK, "relative h-full p-2 rounded-borders")

    def _grid_info(self, grid: str) -> dict[str, Any]:
        cols, rows = self.doc.grid_size(grid)
        return {
            "cols": cols,
            "rows": rows,
            "taken": {f"{c},{r}": pid for (c, r), pid in self.doc.occupied(grid).items()},
        }

    def toolbar(self) -> None:
        screen = self.doc.screen(self.screen_id)
        with ui.row().classes("w-full items-center gap-2 pb-2").mark("home-toolbar"):
            ui.icon("edit")
            ui.label(f"Editing the home screen: {screen.title}").classes("text-lg")
            ui.space()
            ui.button("Add screen", icon="add", on_click=self.add_screen).props("flat").mark("home-add-screen")
            ui.button("Undo", icon="undo", on_click=self.undo).props("flat").mark("home-undo").set_enabled(
                self.undo_doc is not None
            )
            ui.button("Preferences", icon="settings", on_click=lambda: ui.navigate.to(app.url("/preferences"))).props(
                "flat"
            )
            ui.button("Done", icon="check", on_click=lambda: self.set_editing(False)).mark("home-done")

    def grid(self, grid: str, classes: str) -> ui.element:
        cols, rows = self.doc.grid_size(grid)
        element = (
            ui.element("div")
            .classes(f"grid gap-2 w-full {classes}")
            .style(
                f"grid-template-columns: repeat({cols}, minmax(0, 1fr)); grid-template-rows: repeat({rows}, minmax(0, 1fr));"
            )
            .props(f'data-grid="{grid}"')
            .mark(f"home-grid-{'dock' if grid == DOCK else 'screen'}")
        )
        taken = self.doc.occupied(grid)
        with element:
            for r in range(rows):
                for c in range(cols):
                    if (c, r) not in taken:
                        self.free_cell(grid, c, r)
            for p in self.doc.placements(grid):
                self.tile(grid, p)
        return element

    def free_cell(self, grid: str, col: int, row: int) -> None:
        cell = (
            ui.element("div")
            .style(f"grid-column: {col + 1}; grid-row: {row + 1};")
            .props(f"data-cell data-col={col} data-row={row}")
            .mark(f"home-cell-{'dock' if grid == DOCK else 'screen'}-{col}-{row}")
        )
        with cell:
            if self.editing:
                cell.classes("home-cell-edit")
                ui.icon("add")
                cell.on("click", lambda: self.pick(grid, col, row))
            else:
                with ui.context_menu():
                    ui.menu_item("Edit home screen", on_click=lambda: self.set_editing(True)).mark(
                        "home-cell-menu-edit"
                    )

    def tile(self, grid: str, p: Placement) -> None:
        with (
            ui.element("div")
            .classes("relative min-w-0 min-h-0")
            .style(_span_style(p))
            .props(f'data-tile="{p.id}" data-cs={p.col_span} data-rs={p.row_span}')
            .mark(f"home-tile-{p.id}")
        ):
            # The card is only the background and border, so its opacity leaves the widget opaque.
            ui.card().classes("home-tile-bg").style(f"opacity: {self.doc.tile_opacity};")
            content = ui.element("div").classes(
                "home-tile-content w-full h-full overflow-hidden rounded flex items-center justify-center"
            )
            if self.doc.size != 100:
                # Scales the widget's text, icons and spacing; with zoom, 100% still fills the tile.
                content.style(f"zoom: {self.doc.size / 100};")
            if self.editing:
                content.props("inert")
            with content:
                self.render(p)
            if self.editing:
                with (
                    ui.element("div")
                    .classes("absolute inset-0 z-10 rounded-lg cursor-move border-2 border-dashed border-primary")
                    .mark(f"home-overlay-{p.id}")
                ):
                    with ui.context_menu():
                        self.tile_menu(grid, p)
                    with (
                        ui.button(icon="more_vert")
                        .props("flat round dense size=sm")
                        .classes("absolute top-0 right-0")
                        .mark(f"home-tile-menu-{p.id}")
                    ):
                        with ui.menu():
                            self.tile_menu(grid, p)

    def render(self, p: Placement) -> None:
        """Build a widget; a missing or failing one is a placeholder, and keeps its place."""
        box = ui.element("div").classes("w-full h-full flex items-center justify-center")
        with box:
            try:
                app.widget_info(p.widget).render(p.widget, **p.options)
            except WidgetNotFound:
                box.clear()
                with box:
                    _placeholder("extension_off", f"{p.widget}: not installed", f"home-missing-{p.id}")
            except Exception as e:  # noqa: BLE001 - one widget must not break the home screen
                log.warning("home screen: widget %s failed", p.widget, exc_info=True)
                box.clear()
                with box:
                    _placeholder("error_outline", f"{p.widget}: {type(e).__name__}: {e}", f"home-failed-{p.id}")

    def tile_menu(self, grid: str, p: Placement) -> None:
        ui.menu_item("Edit", on_click=lambda: self.edit(p.id)).mark(f"home-edit-{p.id}")
        ui.menu_item("Move to…", on_click=lambda: self.move_to(p.id)).mark(f"home-move-{p.id}")
        ui.menu_item("Delete", on_click=lambda: self.delete(p.id)).mark(f"home-delete-{p.id}")

    def dots(self) -> None:
        with ui.row().classes("w-full justify-center items-center gap-2 shrink-0").mark("home-dots"):
            for s in self.doc.screens:
                current = s.id == self.screen_id
                dot = (
                    ui.element("div")
                    .classes("cursor-pointer rounded-full")
                    .style(f"background: {s.color}; height: 12px; width: {'32px' if current else '12px'};")
                    .mark(f"home-dot-{s.id}")
                )
                if self.slide and current:
                    dot.classes("home-dot-grow")
                elif self.slide and s.id == self.previous_screen:
                    dot.classes("home-dot-shrink")
                dot.tooltip(s.title)
                dot.on("click", lambda s=s: self.show(s.id))

    # -- state ------------------------------------------------------------------------

    def set_editing(self, editing: bool) -> None:
        if editing == self.editing:
            return
        self.editing = editing
        if not editing:
            self.undo_doc = None
        self.body.refresh()

    def show(self, screen_id: str, slide: int = 0) -> None:
        if screen_id == self.screen_id:
            return
        ids = [s.id for s in self.doc.screens]
        self.slide = slide or (1 if ids.index(screen_id) > ids.index(self.screen_id) else -1)
        self.previous_screen, self.screen_id = self.screen_id, screen_id
        state.remember_screen(screen_id)
        self.body.refresh()

    def follow(self) -> None:
        """Follow the layout's changes made elsewhere (another window or machine)."""
        if state.revision == self.seen:
            return
        self.seen = state.revision
        self.doc, self.error = current_layout()
        self.screen_id = self._valid_screen(self.screen_id)
        if self.editing:
            self.notify("The home screen was changed elsewhere: showing the new layout.", type="info")
        self.body.refresh()

    def apply(self, change: Callable[..., HomeScreens], *args: Any, **kwargs: Any) -> bool:
        """Apply a change from :mod:`.model` and save it; a refused one is notified."""
        try:
            new = change(self.doc, *args, **kwargs)
        except LayoutError as e:
            self.notify(str(e), type="warning")
            return False
        self.undo_doc, self.doc = self.doc, new
        save_layout(new)
        self.seen = state.revision
        self.body.refresh()
        return True

    # -- actions ----------------------------------------------------------------------

    def on_drop(self, e: events.GenericEventArguments) -> None:
        a = e.args
        try:
            _, p = self.doc.find(a["id"])
        except LayoutError as error:
            self.notify(str(error), type="warning")
            return
        if a["grid"] != DOCK and a["grid"] != self.screen_id:
            return
        self.apply(model.move, a["id"], a["grid"], int(a["col"]), int(a["row"]), **_limits(p.widget))

    def on_swipe(self, e: events.GenericEventArguments) -> None:
        if self.editing:
            return
        ids = [s.id for s in self.doc.screens]
        index = ids.index(self.screen_id) + int(e.args["direction"])
        if 0 <= index < len(ids):
            self.show(ids[index], slide=int(e.args["direction"]))

    def undo(self) -> None:
        if self.undo_doc is None:
            return
        previous, self.undo_doc = self.undo_doc, None
        self.doc = previous
        self.screen_id = self._valid_screen(self.screen_id)
        save_layout(previous)
        self.seen = state.revision
        self.body.refresh()

    def revert(self) -> None:
        revert_layout()
        self.seen = state.revision
        self.doc, self.error = current_layout()
        self.screen_id = self._valid_screen(None)
        self.body.refresh()

    def add_screen(self) -> None:
        try:
            new, screen = model.add_screen(self.doc)
        except LayoutError as e:
            self.notify(str(e), type="warning")
            return
        self.apply(lambda _doc: new)
        self.show(screen.id)

    def delete(self, placement_id: str) -> None:
        if self.apply(model.remove, placement_id):
            self.notify("Widget deleted (Undo brings it back).")

    async def pick(self, grid: str, col: int, row: int) -> None:
        """Add a widget at a free cell: an app shortcut, or any app's widget."""
        choices: list[tuple[str, dict[str, Any], tuple[int, int]]] = []
        with self.dialogs, ui.dialog() as dialog, ui.card().classes("w-[36rem] max-w-full"):
            ui.label("Add a widget").classes("text-lg")
            with ui.scroll_area().classes("h-96"):
                with ui.list().props("dense separator").classes("w-full"):
                    ui.item_label("Apps").props("header")
                    for name in launchable_apps():
                        target = app.context.manager.get_app(name)
                        self._pick_item(
                            dialog,
                            choices,
                            target.icon,
                            target.title,
                            target.description,
                            (SHORTCUT, {"app": name}, (1, 1)),
                            f"home-pick-app-{name}",
                        )
                    ui.item_label("Widgets").props("header")
                    for widget_id, info in app.context.manager.all_widgets():
                        if widget_id == SHORTCUT:
                            continue
                        size = (info.size[0], 1) if grid == DOCK else info.size
                        span = model.fit_span(self.doc, grid, col, row, size, info.min_size)
                        self._pick_item(
                            dialog,
                            choices,
                            info.icon,
                            info.title,
                            info.description or widget_id,
                            (widget_id, {}, span) if span else None,
                            f"home-pick-{widget_id}",
                        )
            ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
        index = await dialog
        dialog.delete()
        if index is None:
            return
        widget_id, options, span = choices[index]
        self.apply(lambda doc: model.place(doc, grid, widget_id, col, row, span, options, **_limits(widget_id))[0])

    @staticmethod
    def _pick_item(
        dialog: ui.dialog,
        choices: list[Any],
        icon: str,
        title: str,
        caption: str,
        choice: tuple[str, dict[str, Any], tuple[int, int]] | None,
        mark: str,
    ) -> None:
        index = len(choices)
        choices.append(choice)
        item = ui.item(on_click=lambda: dialog.submit(index)).mark(mark)
        if choice is None:
            item.props("disable")
            caption = f"{caption} (no room here)"
        with item:
            with ui.item_section().props("avatar"):
                ui.icon(icon)
            with ui.item_section():
                ui.item_label(title)
                ui.item_label(caption).props("caption")

    async def edit(self, placement_id: str) -> None:
        """The widget, its span and its options."""
        try:
            grid, p = self.doc.find(placement_id)
        except LayoutError as e:
            self.notify(str(e), type="warning")
            return
        cols, rows = self.doc.grid_size(grid)
        infos: dict[str, WidgetInfo] = dict(app.context.manager.all_widgets())
        names = {wid: f"{info.title} ({wid})" for wid, info in infos.items()}
        if p.widget not in names:
            names[p.widget] = f"{p.widget} (not installed)"
        forms: dict[str, Any] = {}

        with self.dialogs, ui.dialog() as dialog, ui.card().classes("w-[32rem] max-w-full"):
            ui.label("Edit the widget").classes("text-lg")
            select = ui.select(names, value=p.widget, label="Widget").classes("w-full").mark("home-edit-widget")
            _with_icons(select, [infos[wid].icon if wid in infos else "extension_off" for wid in names])
            with ui.row().classes("w-full gap-4"):
                col_span = ui.number("Columns", value=p.col_span, min=1, max=cols, step=1, precision=0).mark(
                    "home-edit-cols"
                )
                row_span = ui.number("Rows", value=p.row_span, min=1, max=rows, step=1, precision=0).mark(
                    "home-edit-rows"
                )
                if grid == DOCK:
                    row_span.disable()

            @ui.refreshable
            def options_form() -> None:
                forms.clear()
                widget_id = select.value
                current = p.options if widget_id == p.widget else {}
                if widget_id == SHORTCUT:
                    apps = {n: app.context.manager.get_app(n).title for n in launchable_apps()}
                    chosen = current.get("app", "")
                    if chosen and chosen not in apps:
                        apps[chosen] = f"{chosen} (not installed)"
                    forms["app"] = (
                        ui.select(apps, value=chosen or None, label="App").classes("w-full").mark("home-edit-app")
                    )
                    forms["color"] = (  # empty: the theme's color
                        ui.color_input("Icon color", value=str(current.get("color", "")), preview=True)
                        .classes("w-full")
                        .mark("home-edit-color")
                    )
                    return
                info = infos.get(widget_id)
                if info is None or info.options is None:
                    return
                try:
                    value = info.options.model_validate(current)
                except ValidationError:
                    value = info.options()
                forms["model"] = PydanticForm(value, show_submit=False).mark("home-edit-options")

            def chosen_widget() -> None:
                info = infos.get(select.value)
                if info is not None and select.value != p.widget:
                    col_span.value, row_span.value = info.size[0], 1 if grid == DOCK else info.size[1]
                options_form.refresh()

            select.on_value_change(chosen_widget)
            options_form()

            def save() -> None:
                if "app" in forms:
                    if not forms["app"].value:
                        self.notify("Choose an app.", type="warning")
                        return
                    options: dict[str, Any] = {"app": forms["app"].value}
                    if forms["color"].value:
                        options["color"] = forms["color"].value
                elif "model" in forms:
                    value = forms["model"].validate()
                    if value is None:
                        return
                    options = value.model_dump(mode="json", exclude_defaults=True)
                else:
                    options = {}
                span = (int(col_span.value or 1), int(row_span.value or 1))
                if self.apply(
                    model.update, placement_id, widget=select.value, span=span, options=options, **_limits(select.value)
                ):
                    dialog.submit(True)

            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
                ui.button("Save", on_click=save).mark("home-edit-save")
        await dialog
        dialog.delete()

    async def move_to(self, placement_id: str) -> None:
        """Move a widget to the first free spot of the dock or another screen."""
        try:
            grid, p = self.doc.find(placement_id)
        except LayoutError as e:
            self.notify(str(e), type="warning")
            return
        targets = {DOCK: "The dock"} | {s.id: f"Screen: {s.title}" for s in self.doc.screens}
        targets.pop(grid)
        with self.dialogs, ui.dialog() as dialog, ui.card().classes("w-80"):
            ui.label("Move to").classes("text-lg")
            target = (
                ui.select(targets, value=next(iter(targets)), label="Where").classes("w-full").mark("home-move-target")
            )
            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
                ui.button("Move", on_click=lambda: dialog.submit(target.value)).mark("home-move-ok")
        where = await dialog
        dialog.delete()
        if where is not None:
            self.apply(model.move_to_screen, placement_id, where, **_limits(p.widget))


def save_here(doc: HomeScreens) -> None:
    """Save a change a widget made and already shows (the welcome), without redrawing this
    window's home page; other windows and machines follow it as usual."""
    save_layout(doc)
    page = pages.get(ui.context.client.id)
    if page is not None:
        page.doc, page.seen = doc, state.revision


@app.page("/", title="Home")
def home_page() -> None:
    HomePage()


@app.header_menu
def header_menu() -> None:
    ui.menu_item("Edit home screen", on_click=edit_from_menu).mark("home-menu-edit")
    ui.menu_item("Home screen preferences", on_click=lambda: ui.navigate.to(app.url("/preferences"))).mark(
        "home-menu-preferences"
    )
    ui.menu_item("Home screen help", on_click=help_dialog).mark("home-menu-help")


def edit_from_menu() -> None:
    client = ui.context.client
    page = pages.get(client.id)
    if page is not None and page.alive:
        page.set_editing(True)
        return
    state.pending_edit.add(client.id)
    ui.navigate.to(app.url())
