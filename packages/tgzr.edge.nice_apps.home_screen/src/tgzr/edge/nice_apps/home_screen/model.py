"""The home screen's layout: the ``home_screens`` user document and the pure
functions that change it.

A layout has a **dock** (one row of ``dock_columns`` cells) and **screens**
(``columns`` x ``rows`` cells each, in list order). A grid is named by
:data:`DOCK` or by a screen's id. Every widget on a grid is a
:class:`Placement`: its top-left cell and its span.

Every change returns a new :class:`HomeScreens` and never changes the one it
was given, or raises :class:`LayoutError` with a message for the user.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from pydantic import BaseModel, Field, JsonValue

DOCK = "dock"
DEFAULT_COLOR = "#5c6bc0"
# Screen colors offered by the preferences page and given to new screens in turn.
PALETTE = ("#5c6bc0", "#26a69a", "#ef6c00", "#ab47bc", "#42a5f5", "#d4e157", "#ec407a", "#8d6e63")

DOCK_HEIGHT = 96  # pixels
DOCK_HEIGHT_RANGE = (48, 320)
SIZE_RANGE = (50, 200)  # percent

Size = tuple[int, int]  # (columns, rows)
Cell = tuple[int, int]  # (col, row)


class LayoutError(ValueError):
    """A change the layout refuses; the message is for the user."""


def new_id() -> str:
    return uuid.uuid4().hex


class Placement(BaseModel):
    """One widget on a grid."""

    id: str
    widget: str  # "widget:<app>:<name>"
    col: int = Field(default=0, ge=0)  # the top-left cell, 0-based
    row: int = Field(default=0, ge=0)
    col_span: int = Field(default=1, ge=1)
    row_span: int = Field(default=1, ge=1)
    options: dict[str, JsonValue] = {}  # validated by the widget's options model when rendered

    def cells(self) -> set[Cell]:
        return {
            (c, r) for c in range(self.col, self.col + self.col_span) for r in range(self.row, self.row + self.row_span)
        }


class Screen(BaseModel):
    id: str
    title: str = "Home"
    color: str = DEFAULT_COLOR  # "#rrggbb"
    placements: list[Placement] = []


class HomeScreens(BaseModel):
    """The ``home_screens`` user document. No screens: never set up, the app
    builds the default layout."""

    columns: int = Field(default=8, ge=1, le=24, description="Columns of each screen")
    rows: int = Field(default=5, ge=1, le=16, description="Rows of each screen")
    dock_columns: int = Field(default=8, ge=1, le=24, description="Columns of the dock")
    tile_opacity: float = Field(
        default=0, ge=0.0, le=1.0, description="Opacity of a widget's background and border (not of the widget)"
    )
    dock_height: int = Field(
        default=DOCK_HEIGHT,
        ge=DOCK_HEIGHT_RANGE[0],
        le=DOCK_HEIGHT_RANGE[1],
        description="Height of the dock, in pixels",
    )
    dock_opacity: float = Field(default=0.5, ge=0.0, le=1.0, description="Opacity of the dock's background")
    dock_chrome: bool = Field(default=True, description="Dock in the theme's chrome color (else grey)")
    size: int = Field(
        default=100,
        ge=SIZE_RANGE[0],
        le=SIZE_RANGE[1],
        description="Size of the widgets' content (text, icons), in percent",
    )
    show_welcome: bool = Field(
        default=True, description="The clock shows the welcome until every step of Getting started is ticked"
    )
    welcome_steps: list[str] = Field(default=[], description="The welcome checklist's steps the user ticked")
    shortcut_tooltips: bool = Field(default=True, description="App shortcuts show the app's description on hover")
    dock: list[Placement] = []
    screens: list[Screen] = []

    # -- reading ----------------------------------------------------------------

    def screen(self, screen_id: str) -> Screen:
        for screen in self.screens:
            if screen.id == screen_id:
                return screen
        raise LayoutError("This screen no longer exists.")

    def grid_size(self, grid: str) -> Size:
        if grid == DOCK:
            return self.dock_columns, 1
        self.screen(grid)
        return self.columns, self.rows

    def placements(self, grid: str) -> list[Placement]:
        return self.dock if grid == DOCK else self.screen(grid).placements

    def grid_title(self, grid: str) -> str:
        return "the dock" if grid == DOCK else f"screen {self.screen(grid).title!r}"

    def find(self, placement_id: str) -> tuple[str, Placement]:
        """The grid holding a placement, and the placement."""
        for p in self.dock:
            if p.id == placement_id:
                return DOCK, p
        for screen in self.screens:
            for p in screen.placements:
                if p.id == placement_id:
                    return screen.id, p
        raise LayoutError("This widget is no longer on the home screen.")

    def occupied(self, grid: str, ignore: str | None = None) -> dict[Cell, str]:
        """The cells of a grid taken by a placement, with its id."""
        return {cell: p.id for p in self.placements(grid) if p.id != ignore for cell in p.cells()}


# -- placements -----------------------------------------------------------------------


def _within(span: Size, min_size: Size, max_size: Size | None) -> bool:
    upper = max_size or (10_000, 10_000)
    return min_size[0] <= span[0] <= upper[0] and min_size[1] <= span[1] <= upper[1]


def check(doc: HomeScreens, grid: str, p: Placement, *, min_size: Size = (1, 1), max_size: Size | None = None) -> None:
    """Raise :class:`LayoutError` unless ``p`` fits on ``grid`` (inside it, on
    free cells, within the widget's sizes)."""
    cols, rows = doc.grid_size(grid)
    span = (p.col_span, p.row_span)
    if not _within(span, min_size, max_size):
        upper = f", at most {max_size[0]}x{max_size[1]}" if max_size else ""
        raise LayoutError(f"This widget takes at least {min_size[0]}x{min_size[1]} cells{upper}.")
    if p.col + p.col_span > cols or p.row + p.row_span > rows:
        raise LayoutError(
            f"{p.col_span}x{p.row_span} cells do not fit there on {doc.grid_title(grid)} ({cols}x{rows})."
        )
    taken = doc.occupied(grid, ignore=p.id)
    if any(cell in taken for cell in p.cells()):
        raise LayoutError("These cells are taken by another widget.")


def fit_span(
    doc: HomeScreens, grid: str, col: int, row: int, size: Size, min_size: Size = (1, 1), ignore: str | None = None
) -> Size | None:
    """The largest span from ``size`` down to ``min_size`` that fits at
    ``(col, row)`` on ``grid``, or None."""
    cols, rows = doc.grid_size(grid)
    taken = doc.occupied(grid, ignore=ignore)
    for h in range(size[1], min_size[1] - 1, -1):
        for w in range(size[0], min_size[0] - 1, -1):
            if col + w > cols or row + h > rows:
                continue
            if not any((c, r) in taken for c in range(col, col + w) for r in range(row, row + h)):
                return w, h
    return None


def first_free(doc: HomeScreens, grid: str, span: Size, ignore: str | None = None) -> Cell | None:
    """The first cell, in reading order, where ``span`` fits on ``grid``."""
    cols, rows = doc.grid_size(grid)
    taken = doc.occupied(grid, ignore=ignore)
    for r in range(rows - span[1] + 1):
        for c in range(cols - span[0] + 1):
            if not any((cc, rr) in taken for cc in range(c, c + span[0]) for rr in range(r, r + span[1])):
                return c, r
    return None


def place(
    doc: HomeScreens,
    grid: str,
    widget: str,
    col: int,
    row: int,
    span: Size = (1, 1),
    options: dict[str, JsonValue] | None = None,
    *,
    min_size: Size = (1, 1),
    max_size: Size | None = None,
) -> tuple[HomeScreens, Placement]:
    """Add a widget to a grid."""
    p = Placement(
        id=new_id(), widget=widget, col=col, row=row, col_span=span[0], row_span=span[1], options=options or {}
    )
    check(doc, grid, p, min_size=min_size, max_size=max_size)
    new = doc.model_copy(deep=True)
    new.placements(grid).append(p)
    return new, p


def _replace(doc: HomeScreens, placement_id: str, grid: str, p: Placement) -> HomeScreens:
    """``doc`` with the placement removed from where it is and ``p`` added to ``grid``."""
    new = remove(doc, placement_id)
    new.placements(grid).append(p)
    return new


def update(
    doc: HomeScreens,
    placement_id: str,
    *,
    widget: str | None = None,
    span: Size | None = None,
    options: dict[str, JsonValue] | None = None,
    min_size: Size = (1, 1),
    max_size: Size | None = None,
) -> HomeScreens:
    """Change a placed widget: which widget, its span, its options."""
    grid, p = doc.find(placement_id)
    changed = p.model_copy(
        update={
            "widget": widget if widget is not None else p.widget,
            "col_span": span[0] if span else p.col_span,
            "row_span": span[1] if span else p.row_span,
            "options": options if options is not None else p.options,
        }
    )
    check(doc, grid, changed, min_size=min_size, max_size=max_size)
    return _replace(doc, placement_id, grid, changed)


def move(
    doc: HomeScreens,
    placement_id: str,
    grid: str,
    col: int,
    row: int,
    *,
    min_size: Size = (1, 1),
    max_size: Size | None = None,
) -> HomeScreens:
    """Move a widget to ``(col, row)`` on ``grid`` (the same or another one).
    Into the dock, a taller widget is shrunk to one row when it allows it."""
    _, p = doc.find(placement_id)
    row_span = p.row_span
    if grid == DOCK and row_span > 1:
        if min_size[1] > 1:
            raise LayoutError(f"This widget needs {min_size[1]} rows: it cannot go in the dock.")
        row_span = 1
    moved = p.model_copy(update={"col": col, "row": row, "row_span": row_span})
    check(doc, grid, moved, min_size=min_size, max_size=max_size)
    return _replace(doc, placement_id, grid, moved)


def move_to_screen(
    doc: HomeScreens, placement_id: str, grid: str, *, min_size: Size = (1, 1), max_size: Size | None = None
) -> HomeScreens:
    """Move a widget to the first free spot of another grid."""
    source, p = doc.find(placement_id)
    if source == grid:
        return doc
    span = (p.col_span, 1 if grid == DOCK else p.row_span)
    spot = first_free(doc, grid, span)
    if spot is None:
        raise LayoutError(f"No room for {span[0]}x{span[1]} cells on {doc.grid_title(grid)}.")
    return move(doc, placement_id, grid, *spot, min_size=min_size, max_size=max_size)


def remove(doc: HomeScreens, placement_id: str) -> HomeScreens:
    grid, _ = doc.find(placement_id)
    new = doc.model_copy(deep=True)
    placements = new.placements(grid)
    placements[:] = [p for p in placements if p.id != placement_id]
    return new


# -- grid sizes -----------------------------------------------------------------------


def out_of_bounds(doc: HomeScreens, columns: int, rows: int, dock_columns: int) -> list[str]:
    """The widgets that would not fit with these grid sizes, described for the user."""
    found = [f"{p.widget} in the dock" for p in doc.dock if p.col + p.col_span > dock_columns]
    for screen in doc.screens:
        found += [
            f"{p.widget} on screen {screen.title!r}"
            for p in screen.placements
            if p.col + p.col_span > columns or p.row + p.row_span > rows
        ]
    return found


def resize_grids(doc: HomeScreens, columns: int, rows: int, dock_columns: int) -> HomeScreens:
    """New grid sizes; refused while widgets would fall outside them."""
    outside = out_of_bounds(doc, columns, rows, dock_columns)
    if outside:
        raise LayoutError("Move or delete these widgets first, they would not fit: " + ", ".join(outside) + ".")
    return doc.model_copy(deep=True, update={"columns": columns, "rows": rows, "dock_columns": dock_columns})


def set_appearance(
    doc: HomeScreens,
    *,
    tile_opacity: float | None = None,
    dock_opacity: float | None = None,
    dock_height: int | None = None,
    size: int | None = None,
    dock_chrome: bool | None = None,
    shortcut_tooltips: bool | None = None,
) -> HomeScreens:
    """The look of the home: the opacity of the widgets' and the dock's
    backgrounds, the dock's height, the size of the widgets' content, the app
    shortcuts' tooltips."""
    update: dict[str, float | int] = {}
    for name, value in (("tile_opacity", tile_opacity), ("dock_opacity", dock_opacity)):
        if value is not None:
            if not 0.0 <= value <= 1.0:
                raise LayoutError("The opacity goes from 0 to 1.")
            update[name] = round(value, 2)
    if dock_height is not None:
        low, high = DOCK_HEIGHT_RANGE
        if not low <= dock_height <= high:
            raise LayoutError(f"The dock's height goes from {low} to {high} pixels.")
        update["dock_height"] = dock_height
    if size is not None:
        low, high = SIZE_RANGE
        if not low <= size <= high:
            raise LayoutError(f"The size goes from {low}% to {high}%.")
        update["size"] = size
    if dock_chrome is not None:
        update["dock_chrome"] = dock_chrome
    if shortcut_tooltips is not None:
        update["shortcut_tooltips"] = shortcut_tooltips
    return doc.model_copy(deep=True, update=update)


# -- welcome ----------------------------------------------------------------------------


def set_welcome(doc: HomeScreens, show: bool) -> HomeScreens:
    """Show the welcome message on the clock again, or hide it (once clicked)."""
    return doc.model_copy(deep=True, update={"show_welcome": bool(show)})


def set_welcome_step(doc: HomeScreens, step: str, done: bool) -> HomeScreens:
    """Tick (``done``) or untick a step of the welcome checklist."""
    if not step:
        raise LayoutError("A welcome step needs a name.")
    steps = [s for s in doc.welcome_steps if s != step] + ([step] if done else [])
    return doc.model_copy(deep=True, update={"welcome_steps": steps})


# -- screens --------------------------------------------------------------------------


def add_screen(doc: HomeScreens, title: str | None = None, color: str | None = None) -> tuple[HomeScreens, Screen]:
    n = len(doc.screens)
    screen = Screen(
        id=new_id(), title=(title or "").strip() or f"Screen {n + 1}", color=color or PALETTE[n % len(PALETTE)]
    )
    new = doc.model_copy(deep=True)
    new.screens.append(screen)
    return new, screen


def edit_screen(doc: HomeScreens, screen_id: str, *, title: str | None = None, color: str | None = None) -> HomeScreens:
    new = doc.model_copy(deep=True)
    screen = new.screen(screen_id)
    if title is not None:
        if not title.strip():
            raise LayoutError("A screen needs a title.")
        screen.title = title.strip()
    if color is not None:
        screen.color = color
    return new


def delete_screen(doc: HomeScreens, screen_id: str) -> HomeScreens:
    doc.screen(screen_id)
    if len(doc.screens) == 1:
        raise LayoutError("The home screen keeps at least one screen.")
    new = doc.model_copy(deep=True)
    new.screens = [s for s in new.screens if s.id != screen_id]
    return new


def reorder_screens(doc: HomeScreens, screen_ids: Iterable[str]) -> HomeScreens:
    ids = list(screen_ids)
    if sorted(ids) != sorted(s.id for s in doc.screens):
        raise LayoutError("The screens changed meanwhile: try again.")
    new = doc.model_copy(deep=True)
    new.screens = [new.screen(i) for i in ids]
    return new


def move_screen(doc: HomeScreens, old_index: int, new_index: int) -> HomeScreens:
    ids = [s.id for s in doc.screens]
    ids.insert(new_index, ids.pop(old_index))
    return reorder_screens(doc, ids)


# -- defaults -------------------------------------------------------------------------


def default_dock(dock_columns: int, help_widget: str, clock_widget: str, preferences_widget: str) -> list[Placement]:
    """The dock before the user sets one up: help at the left, a clock in the
    center, preferences at the right. A small dock drops the clock, then the
    preferences. Its ids are stable."""
    dock = [Placement(id="default-help", widget=help_widget, col=0)]
    if dock_columns >= 2:
        dock.append(Placement(id="default-preferences", widget=preferences_widget, col=dock_columns - 1))
    free = dock_columns - 2  # the columns between help and preferences
    if free >= 1:
        span = min(2, free)
        col = max(1, (dock_columns - span) // 2)
        if col + span <= dock_columns - 1:
            dock.insert(1, Placement(id="default-clock", widget=clock_widget, col=col, col_span=span))
    return dock


def default_layout(
    app_names: Iterable[str], shortcut_widget: str, base: HomeScreens | None = None, dock: Iterable[Placement] = ()
) -> HomeScreens:
    """The layout before the user sets one up: a shortcut per app, one cell
    each in reading order, on as many screens as needed (``base`` gives the
    grid sizes and the dock; ``dock`` is used when the base's dock is empty).
    Its ids are stable (they do not change from one load to the next)."""
    doc = (base or HomeScreens()).model_copy(deep=True, update={"screens": []})
    if not doc.dock:
        doc.dock = [p.model_copy() for p in dock]
    per_screen = doc.columns * doc.rows
    names = list(app_names)
    for start in range(0, max(len(names), 1), per_screen):
        index = start // per_screen
        screen = Screen(
            id=f"default-{index}",
            title="Home" if index == 0 else f"Apps {index + 1}",
            color=PALETTE[index % len(PALETTE)],
        )
        for i, name in enumerate(names[start : start + per_screen]):
            screen.placements.append(
                Placement(
                    id=f"default-{name}",
                    widget=shortcut_widget,
                    col=i % doc.columns,
                    row=i // doc.columns,
                    options={"app": name},
                )
            )
        doc.screens.append(screen)
    return doc
