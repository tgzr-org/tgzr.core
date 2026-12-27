"""What the app draws: its tab in the right drawer (the favorites, then every app and widget)
and the App Drawer widget (the favorites in a card)."""

from __future__ import annotations

from collections.abc import Callable

from nicegui import ui
from tgzr.edge.nice_apps.apps_drawer.app import (
    DRAWER,
    INSIDE_ITSELF,
    Entry,
    PanelState,
    app,
    current,
    entries,
    follow,
    list_collapsed,
    log,
    panel_state,
    reorder,
    set_favorite,
    start_again,
)
from tgzr.edge.nice_client.actions import ActionContextMenu
from tgzr.edge.nice_client.apps import NiceApp, WidgetInfo
from tgzr.libs.nice.data.sortable import Sortable

CELL, GAP = 80, 8  # pixels: a cell's smallest width and its height, and the space between two
MAX_SPAN = 12  # columns: a wider widget takes the whole width
NAMES, INFO = 130, 220  # pixels: the list's width from which it shows the names, then the descriptions

CSS = f"""
.apps-drawer-favorites {{ container-type: inline-size; }}
.apps-drawer-grid {{ grid-template-columns: repeat(auto-fill, minmax({CELL}px, 1fr)); grid-auto-rows: {CELL}px;
  grid-auto-flow: row dense; }}
.apps-drawer-tile {{ -webkit-touch-callout: none; }}
.apps-drawer-list {{ container-type: inline-size; }}
.apps-drawer-hover {{ display: none; position: absolute; inset: 0; }}
@container (max-width: {INFO - 0.1}px) {{
  .apps-drawer-info {{ display: none; }}
  .apps-drawer-hover {{ display: block; }}
}}
@container (max-width: {NAMES - 0.1}px) {{
  .apps-drawer-list .q-list {{ display: flex; flex-wrap: wrap; }}
  .apps-drawer-list .q-item__label--header {{ flex: 0 0 100%; }}
  .apps-drawer-list .q-item {{ min-width: 0; padding: 4px 6px; }}
  .apps-drawer-list .q-item .q-item__section--avatar {{ padding: 0; }}
  .apps-drawer-name {{ display: none; }}
}}
""" + "\n".join(
    # Fewer columns than the tile takes: the whole width, instead of columns outside the grid.
    f"@container (max-width: {n * (CELL + GAP) - GAP - 0.1:.1f}px) "
    f"{{ .apps-drawer-span-{n} {{ grid-column: 1 / -1 !important; }} }}"
    for n in range(2, MAX_SPAN + 1)
)


def _menu(entry: Entry, element: ui.element) -> ActionContextMenu:
    """The entry's menu, on ``element``. On a touch screen a long press opens it (after 300 ms,
    Quasar's delay): lifting the finger then must not click what is under it."""
    element.on("touchstart.capture.passive", js_handler="(e) => { e.currentTarget.pressedAt = e.timeStamp; }")
    element.on(
        "click.capture",
        js_handler="""(e) => {
            const at = e.currentTarget.pressedAt;
            e.currentTarget.pressedAt = undefined;
            if (at !== undefined && e.timeStamp - at >= 300) { e.preventDefault(); e.stopImmediatePropagation(); }
        }""",
    )
    return ActionContextMenu(entry.context, item=entry.item)


def _launch(target: NiceApp) -> None:
    ui.navigate.to(target.url())


def _render_widget(key: str, info: WidgetInfo) -> None:
    """The widget with its defaults; one that fails says so and breaks nothing else."""
    box = ui.element("div").classes("w-full h-full flex items-center justify-center")
    with box:
        try:
            info.render(key)
        except Exception as e:  # noqa: BLE001 - another app's widget
            log.warning("app drawer: widget %s failed", key, exc_info=True)
            box.clear()
            with box, ui.column().classes("items-center gap-1 p-1 opacity-60").mark(f"apps-drawer-failed-{key}"):
                ui.icon("error_outline").classes("text-2xl text-negative")
                ui.label(f"{info.title}: {type(e).__name__}: {e}").classes("text-xs text-center break-all")


def _favorite_button(key: str) -> None:
    """A star, filled for a favorite: a click changes it."""

    def click() -> None:
        error = set_favorite(key, key not in current()[0])
        if error:
            ui.notify(error, type="warning")

    button = ui.button(on_click=click).props("flat round dense").mark("apps-drawer-star")
    with button:
        tip = ui.tooltip()

    def show(keys: set[str]) -> bool:
        if button.is_deleted:
            return False
        favorite = key in current()[0]
        button.props(f"icon={'star' if favorite else 'star_outline'}")
        tip.set_text("Remove from favorites" if favorite else "Add to favorites")
        return True

    show(set())
    follow(show)
    if key == DRAWER:
        button.disable()
        tip.set_text(INSIDE_ITSELF)


class FavoritesGrid:
    """The favorites as tiles, as many columns as fit: drag them to reorder."""

    def __init__(self) -> None:
        ui.add_css(CSS)
        self.root = ui.element("div").classes("apps-drawer-favorites w-full").mark("apps-drawer-favorites")
        self.dragging = False
        self.draw()
        follow(self.changed)

    def changed(self, keys: set[str]) -> bool:
        if self.root.is_deleted:
            return False
        if not self.dragging:  # this grid shows its own drag already
            self.draw()
        return True

    def draw(self) -> None:
        self.root.clear()
        items, error = current()
        known = {e.key: e for e in entries()}
        with self.root:
            if error:
                ui.label(f"Your favorites cannot be used: {error}").classes("text-negative text-sm")
                ui.button("Start again", on_click=start_again).props("flat dense").mark("apps-drawer-start-again")
                return
            # A favorite that is not installed on this machine keeps its place, and is not shown.
            shown = [known[k] for k in items if k in known]
            if not shown:
                ui.label("No favorites yet: right click (or long press) an app or a widget to add it.").classes(
                    "text-sm opacity-60 p-2"
                ).mark("apps-drawer-empty")
                return
            # Touch: a short hold then a move drags, a longer hold opens the menu, a move scrolls.
            grid = Sortable(vertical=False, align_items="stretch", touch_delay=0.15, on_change=lambda: self.moved())
            grid.classes("apps-drawer-grid w-full").style(f"display: grid; gap: {GAP}px").mark("apps-drawer-grid")
            self.tiles: dict[int, str] = {}
            self.grid = grid
            with grid:
                for entry in shown:
                    self.tiles[self.tile(entry).id] = entry.key

    def moved(self) -> None:
        self.dragging = True
        try:
            reorder([self.tiles[child.id] for child in self.grid if child.id in self.tiles])
        finally:
            self.dragging = False

    def tile(self, entry: Entry) -> ui.element:
        target = entry.target
        cols, rows = (1, 1) if isinstance(target, NiceApp) else target.size
        tile = (
            ui.element("div")
            .classes(f"apps-drawer-tile apps-drawer-span-{min(cols, MAX_SPAN)} min-w-0 min-h-0 overflow-hidden rounded")
            .style(f"grid-column: span {cols}; grid-row: span {rows};")
            .mark(f"apps-drawer-favorite-{entry.key}")
        )
        with tile:
            _menu(entry, tile)
            if isinstance(target, NiceApp):
                with (
                    ui.link(target=target.url())
                    .classes("no-underline text-inherit w-full h-full flex flex-col items-center justify-center gap-1")
                    .mark(f"apps-drawer-open-{entry.key}")
                ):
                    ui.icon(entry.icon).classes("text-3xl")
                    ui.label(entry.title).classes("text-xs text-center leading-tight")
            else:
                _render_widget(entry.key, target)
        return tile


class EntryList:
    """Every app and widget, filtered by the text above them: icons only, icons and names, or
    with their descriptions, as the width allows."""

    def __init__(self, on_collapse: Callable[[], None]) -> None:
        self.rows: list[tuple[Entry, ui.element, ActionContextMenu]] = []
        with ui.row().classes("w-full items-center no-wrap gap-1"):
            ui.input(placeholder="Search", on_change=lambda e: self.filter(e.value or "")).props(
                "dense outlined clearable"
            ).classes("grow min-w-0").mark("apps-drawer-search").add_slot("prepend", '<q-icon name="search" />')
            ui.button(icon="expand_more", on_click=on_collapse).props("flat round dense size=sm").tooltip(
                "Hide the apps and widgets"
            ).mark("apps-drawer-collapse")
        self.headers: dict[str, ui.element] = {}
        found = entries()
        with ui.element("div").classes("apps-drawer-list w-full grow min-h-0 overflow-y-auto") as self.root:
            with ui.list().props("dense").classes("w-full"):
                for title, kind in (("Apps", NiceApp), ("Widgets", WidgetInfo)):
                    self.headers[title] = ui.item_label(title).props("header").classes("px-2 py-1")
                    for entry in found:
                        if isinstance(entry.target, kind):
                            self.row(entry)
            self.nothing = ui.label("Nothing matches.").classes("p-2 opacity-60").mark("apps-drawer-nothing")
            self.nothing.set_visibility(False)
            self.popups = ui.element("div")
        follow(self.changed)

    def row(self, entry: Entry) -> None:
        target = entry.target
        item = ui.item(on_click=lambda: _launch(target) if isinstance(target, NiceApp) else self.popup(entry))
        with item.classes("px-2 rounded").mark(f"apps-drawer-entry-{entry.key}"):
            menu = _menu(entry, item)
            with ui.item_section().props("avatar").classes("min-w-0 pr-3"):
                ui.icon(entry.icon)
            caption = " · ".join(t for t in (entry.source, entry.description) if t)
            with ui.item_section().classes("apps-drawer-name"):
                ui.item_label(entry.title)
                if caption:
                    ui.item_label(caption).props("caption lines=1").classes("apps-drawer-info")
            # Over the row while something is not shown: what gives the tooltip, beside the list.
            with (
                ui.element("div").classes("apps-drawer-hover"),
                ui.tooltip().props('anchor="center left" self="center right"').classes("max-w-xs"),
            ):
                ui.label(entry.title).classes("text-sm")
                if caption:
                    ui.label(caption).classes("text-xs opacity-80")
        self.rows.append((entry, item, menu))

    def filter(self, text: str) -> None:
        shown = set()
        for entry, item, _ in self.rows:
            visible = entry.matches(text)
            item.set_visibility(visible)
            if visible:
                shown.add("Apps" if isinstance(entry.target, NiceApp) else "Widgets")
        for title, header in self.headers.items():
            header.set_visibility(title in shown)
        self.nothing.set_visibility(not shown)

    def changed(self, keys: set[str]) -> bool:
        if self.root.is_deleted:
            return False
        for entry, _, menu in self.rows:
            if entry.key in keys:  # Add to favorites, or Remove
                menu.refresh()
        return True

    def popup(self, entry: Entry) -> None:
        """The live widget, at its default size."""
        info = entry.target
        assert isinstance(info, WidgetInfo)
        cols, rows = info.size
        with self.popups, ui.dialog() as dialog, ui.card().classes("max-w-full").mark("apps-drawer-popup"):
            with ui.row().classes("w-full items-center no-wrap gap-2"):
                ui.icon(entry.icon).classes("text-xl")
                ui.label(entry.title).classes("text-lg grow")
                _favorite_button(entry.key)
                ui.button(icon="close", on_click=dialog.close).props("flat round dense")
            # The card's width follows the widget, never narrower than its title.
            with (
                ui.element("div")
                .classes("self-center max-w-full overflow-hidden")
                .style(f"width: {max(cols * 120, 200)}px; height: {rows * 120}px;")
            ):
                _render_widget(entry.key, info)
        dialog.on("hide", dialog.delete)
        dialog.open()


@app.right_panel
def drawer_panel(tab: ui.tab, shown: NiceApp, path: str) -> None:
    """The favorites, then the list; the list collapsed, a button at the bottom brings it back."""

    def collapse(collapsed: bool) -> None:
        panel_state.save(PanelState(list_collapsed=collapsed))
        draw_list(collapsed)

    def draw_list(collapsed: bool) -> None:
        # The favorites leave half of the height to the list, when it is there.
        top.classes(add="grow min-h-0" if collapsed else "shrink-0", remove="shrink-0" if collapsed else "grow min-h-0")
        top.style(f"max-height: {'none' if collapsed else '50%'}")
        bottom.clear()
        bottom.classes(add="shrink-0" if collapsed else "grow min-h-0", remove="grow min-h-0" if collapsed else "shrink-0")  # fmt: skip
        with bottom:
            if collapsed:
                ui.button(icon="expand_less", on_click=lambda: collapse(False)).props("flat round dense").classes(
                    "self-center"
                ).tooltip("Show the apps and widgets").mark("apps-drawer-expand")
            else:
                EntryList(on_collapse=lambda: collapse(True))

    with ui.column().classes("w-full h-full no-wrap gap-2").mark("apps-drawer-panel"):
        with ui.element("div").classes("w-full overflow-y-auto") as top:
            FavoritesGrid()
        bottom = ui.column().classes("w-full no-wrap gap-2")
        draw_list(list_collapsed())


@app.widget("drawer", title="App Drawer", icon="apps", description="Opens your favorite apps and widgets.")
def drawer_widget() -> None:
    with (
        ui.element("div")
        .classes("w-full h-full flex flex-col items-center justify-center gap-1 cursor-pointer")
        .mark("apps-drawer-widget")
    ):
        ui.icon("apps").classes("text-4xl")
        ui.label("App Drawer").classes("text-sm text-center leading-tight")
        with ui.menu().props("max-height=70vh").classes("max-w-[95vw]") as menu:
            card = ui.element("div").classes("p-2 w-[23rem] max-w-full").mark("apps-drawer-card")

        def shown(open_: bool) -> None:
            card.clear()  # drawn when it opens only: its widgets are live
            if open_:
                with card:
                    FavoritesGrid()

        menu.on_value_change(lambda e: shown(e.value))
