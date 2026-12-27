"""The dialog that adds a widget at a free cell: every app (as a shortcut) and widget, in a
large window, filtered by the text above them."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from nicegui import ui
from tgzr.edge.nice_apps.home_screen.app import SHORTCUT, app, launchable_apps
from tgzr.edge.nice_client.apps import WidgetInfo, parse_widget_id

APPS, WIDGETS = "Apps", "Widgets"

# Quasar limits a dialog's width to 560px: hence the !important.
CARD = "w-[72rem] !max-w-full h-[85vh] no-wrap gap-3"
GRID = "display: grid; grid-template-columns: repeat(auto-fill, minmax(min(16rem, 100%), 1fr)); gap: 8px"


@dataclass(frozen=True)
class Choice:
    section: str
    mark: str
    title: str
    icon: str
    description: str
    source: str  # a widget's app title
    widget_id: str
    options: dict[str, Any]
    span: tuple[int, int] | None  # columns and rows; None: no room at this cell

    def matches(self, text: str) -> bool:
        """Every word of ``text`` is in the title, the description or the widget's app."""
        where = f"{self.title} {self.description} {self.source}".casefold()
        return all(word in where for word in text.casefold().split())


def choices(fit: Callable[[WidgetInfo], tuple[int, int] | None]) -> list[Choice]:
    """The apps, then the widgets, each by title; ``fit`` gives a widget's span at the cell."""
    manager = app.context.manager
    apps = [
        Choice(APPS, f"app-{a.name}", a.title, a.icon, a.description, "", SHORTCUT, {"app": a.name}, (1, 1))
        for a in map(manager.get_app, launchable_apps())
    ]
    widgets = [
        Choice(
            WIDGETS,
            widget_id,
            info.title,
            info.icon,
            info.description,
            manager.get_app(parse_widget_id(widget_id)[0]).title,
            widget_id,
            {},
            fit(info),
        )
        for widget_id, info in manager.all_widgets()
        if widget_id != SHORTCUT  # the apps, above
    ]

    def by_title(c: Choice) -> tuple[str, str]:
        return c.title.casefold(), c.mark

    return sorted(apps, key=by_title) + sorted(widgets, key=by_title)


async def pick_widget(found: list[Choice]) -> Choice | None:
    """Ask for one of ``found``; None when the dialog is closed without choosing."""
    with ui.dialog() as dialog, ui.card().classes(CARD).mark("home-picker"):
        with ui.row().classes("w-full items-center no-wrap"):
            ui.label("Add a widget").classes("text-lg grow")
            ui.button(icon="close", on_click=lambda: dialog.submit(None)).props("flat round dense").mark(
                "home-picker-close"
            )
        ui.input(placeholder="Search apps and widgets", on_change=lambda e: show(e.value or "")).props(
            "dense outlined clearable autofocus"
        ).classes("w-full").mark("home-picker-search").add_slot("prepend", '<q-icon name="search" />')
        items: list[tuple[Choice, ui.element]] = []
        headers: dict[str, ui.element] = {}
        with ui.element("div").classes("w-full grow min-h-0 overflow-y-auto"):
            for section in (APPS, WIDGETS):
                headers[section] = ui.item_label(section).props("header").classes("px-1")
                with ui.element("div").classes("w-full pb-2").style(GRID):
                    items += [(c, _tile(c, dialog)) for c in found if c.section == section]
            nothing = ui.label("Nothing matches.").classes("p-2 opacity-60").mark("home-picker-nothing")

    def show(text: str) -> None:
        shown = set()
        for choice, item in items:
            visible = choice.matches(text)
            item.set_visibility(visible)
            if visible:
                shown.add(choice.section)
        for section, header in headers.items():
            header.set_visibility(section in shown)
        nothing.set_visibility(not shown)

    show("")
    choice = await dialog
    dialog.delete()
    return choice


def _tile(choice: Choice, dialog: ui.dialog) -> ui.element:
    item = ui.item(on_click=(lambda: dialog.submit(choice)) if choice.span else None)
    item.classes("rounded border border-current/20 px-3 py-2").mark(f"home-pick-{choice.mark}")
    if choice.span is None:
        item.props("disable")
    with item:
        with ui.item_section().props("avatar").classes("min-w-0 pr-3"):
            ui.icon(choice.icon).classes("text-3xl")
        with ui.item_section():
            ui.item_label(choice.title)
            if choice.description:
                ui.item_label(choice.description).props("caption lines=2")
            details = [choice.source] if choice.source else []
            if choice.span is None:
                details.append("no room here")
            elif choice.section == WIDGETS:
                details.append(f"{choice.span[0]} × {choice.span[1]}")
            if details:
                ui.item_label(" · ".join(details)).props("caption lines=1")
    return item
