"""The browser's state and rules, without UI: the preferences, the open columns,
labels and paths. Rows are ``entities`` ``EntityRow`` objects (any object with
``id``, ``code``, ``name``, ``type``, ``parent_id`` and ``archived``)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field

LabelMode = Literal["name", "code", "both"]


class Preferences(BaseModel):
    """The display options: the top bar and the Preferences page edit them."""

    show_archived: bool = Field(default=False, description="Show archived entities")
    label: LabelMode = Field(default="name", description="What each entity shows: its name, its code, or both")
    column_width: int = Field(
        default=240, ge=160, le=480, description="Default column width, in pixels (drag a column's edge to resize it)"
    )
    show_details: bool = Field(default=True, description="Show the details pane")
    status_color_icons: bool = Field(
        default=False, description="Color each entity's icon with its status color (when its type has a status scheme)"
    )
    search_limit: int = Field(default=50, ge=1, le=500, description="Search results per page")
    search_under_selected: bool = Field(default=False, description="Search only under the selected entity")
    context_in_header: bool = Field(default=True, description="Show the context in the header, on every page")


def label(row: Any, mode: LabelMode) -> str:
    """The text shown for an entity; the code when it has no name."""
    name, code = row.name or "", row.code
    if mode == "code" or not name:
        return code
    if mode == "both":
        return f"{code} · {name}"
    return name


def visible(rows: Iterable[Any], show_archived: bool) -> list[Any]:
    return [r for r in rows if show_archived or not r.archived]


def container_types(types: Iterable[Any]) -> set[str]:
    """The entity types that can have children: those named in a type's ``allowed_parents``.
    (The org has no "has children" query: an entity of such a type may still have none.)"""
    return {parent for t in types for parent in t.allowed_parents}


def code_path(rows: Sequence[Any]) -> str:
    """Readable path, root first, as the client's context shows it: ``PX / T1``."""
    return " / ".join(r.code for r in rows)


@dataclass
class SearchPage:
    """One page of search results, and the search that found it (kept: selecting a
    result does not search again)."""

    text: str
    under: Any | None  # the entity searched below; None: the whole org
    type: str | None
    page: int  # from 0
    per_page: int
    found: list[tuple[Any, list[Any] | None]]  # (row, its entities.path when read)
    more: bool  # a next page exists

    def update_row(self, row: Any) -> None:
        """The same entity read again (its status changed): every result showing it."""
        self.found = [(row if r.id == row.id else r, chain) for r, chain in self.found]

    def summary(self) -> str:
        """``Nothing found``, ``3 found``, or the page's range when there are pages: ``51–100``."""
        if not self.found:
            return "Nothing found" if self.page == 0 else "No more results"
        if self.page == 0 and not self.more:
            return f"{len(self.found)} found"
        first = self.page * self.per_page + 1
        return f"{first}–{first + len(self.found) - 1}"


@dataclass
class Column:
    parent: Any | None  # the entity whose children it lists; None: the roots
    rows: list[Any]
    selected: str | None = None  # id of the selected row

    def selected_row(self) -> Any | None:
        return next((r for r in self.rows if r.id == self.selected), None)


class Columns:
    """The open columns, left to right. Column 0 lists the roots, or, when the
    user reached an entity whose parent they cannot read, that entity alone."""

    def __init__(self) -> None:
        self.columns: list[Column] = []

    def open_roots(self, rows: list[Any]) -> None:
        self.columns = [Column(None, rows)]

    def select(self, level: int, row: Any, children: list[Any] | None = None) -> None:
        """Select ``row`` in column ``level``: the columns after it close, and
        ``children`` (when given: a container) opens as the next column."""
        del self.columns[level + 1 :]
        self.columns[level].selected = row.id
        if children is not None:
            self.columns.append(Column(row, children))

    def back_to(self, level: int) -> None:
        """Keep the path up to ``level`` (-1: none) selected, and its children's column open."""
        del self.columns[level + 2 :]
        if level + 1 < len(self.columns):
            self.columns[level + 1].selected = None

    def from_chain(self, chain: Sequence[Any], levels: Sequence[list[Any]]) -> None:
        """Open the columns down to ``chain[-1]`` (``entities.path``: root first,
        possibly starting below an unreadable ancestor). ``levels[i]`` lists the
        rows of column ``i``; an extra last level is the last entity's children."""
        self.columns = []
        for i, row in enumerate(chain):
            self.columns.append(Column(chain[i - 1] if i else None, levels[i], row.id))
        if len(levels) > len(chain):
            self.columns.append(Column(chain[-1], levels[len(chain)]))

    def replace_rows(self, level: int, rows: list[Any]) -> bool:
        """New rows for column ``level`` (a refresh). False when its selected
        row is gone: the columns after it close."""
        column = self.columns[level]
        column.rows = rows
        if column.selected is not None and column.selected_row() is None:
            column.selected = None
            del self.columns[level + 1 :]
            return False
        return True

    def update_row(self, row: Any) -> None:
        """The same entity read again (its status changed): wherever it is listed, or a parent."""
        for column in self.columns:
            column.rows = [row if r.id == row.id else r for r in column.rows]
            if column.parent is not None and column.parent.id == row.id:
                column.parent = row

    @property
    def path(self) -> list[Any]:
        """The selected rows, root first."""
        out = []
        for column in self.columns:
            row = column.selected_row()
            if row is None:
                break
            out.append(row)
        return out

    @property
    def selected(self) -> Any | None:
        path = self.path
        return path[-1] if path else None
