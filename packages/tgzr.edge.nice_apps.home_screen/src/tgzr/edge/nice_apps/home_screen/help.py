"""How to use the home screen: a dialog, opened by the help widget
(``widget:home_screen:help``) and by the header menu's "Home screen help"."""

from __future__ import annotations

from nicegui import ui

SECTIONS: list[tuple[str, str, list[str]]] = [
    (
        "view_carousel",
        "Screens",
        [
            "The dock, at the top, stays the same on every screen.",
            "Switch screens with the dots under the dock, by swiping left or right, or with the ← and → keys.",
        ],
    ),
    (
        "edit",
        "Edit the home screen",
        [
            "Right click (or long tap) on free space, or choose **Edit home screen** in the header's ⋮ menu.",
            "The header is hidden on the home screen: the small arrow at the top center shows it.",
            "While editing, click a free cell (**+**) to add a widget or an app shortcut.",
            "Drag a widget to move it, on the screen or into the dock.",
            "Right click a widget (or its ⋮) to **Edit** it (its size and options), **Move** it to another "
            "screen, or **Delete** it.",
            "The toolbar has **Add screen**, **Undo**, **Preferences** and **Done** (or press Esc).",
        ],
    ),
    (
        "preferences",
        "Preferences",
        [
            "The home screen's preferences (grid sizes, widget size and opacity, the app shortcuts' tooltips, "
            "the dock, the screens, "
            "**Revert to default**): the preferences widget, **Home screen preferences** in the header's ⋮ menu, "
            "or **Preferences** in the edit toolbar.",
            "The client's own preferences and themes are in the **Manage** app: its Preferences and Themes pages.",
        ],
    ),
    (
        "sync",
        "Kept for you",
        [
            "Your layout is saved on this machine and synced to your other machines.",
        ],
    ),
]


def help_dialog() -> None:
    with ui.dialog() as dialog, ui.card().classes("w-[36rem] max-w-full").mark("home-help-dialog"):
        with ui.row().classes("items-center gap-2"):
            ui.icon("help_outline").classes("text-2xl")
            ui.label("Your home screen").classes("text-lg")
        with ui.scroll_area().classes("h-[60vh]"):
            for icon, title, lines in SECTIONS:
                with ui.row().classes("items-center gap-2 mt-2"):
                    ui.icon(icon)
                    ui.label(title).classes("font-medium")
                with ui.column().classes("gap-1 pl-8"):
                    for line in lines:
                        ui.markdown(line).classes("text-sm")
        with ui.row().classes("w-full justify-end"):
            ui.button("Close", on_click=dialog.close).props("flat").mark("home-help-close")
    dialog.on("hide", dialog.delete)
    dialog.open()
