"""``tgzr.libs.nice.demo``: a NiceGUI page listing the package's elements, with a demo and help for each."""

from __future__ import annotations

import argparse
import inspect
import sys
from typing import Any

DEMO_STORAGE_SECRET = "tgzr.libs.nice.demo"  # a demo only: the theme settings are kept per browser


def page_themes() -> Any:
    """The ThemeManager of the current page; the demo keeps the theme settings per browser."""
    from nicegui import app
    from tgzr.libs.nice.tools.themes import ThemeManager

    if "themes" not in app.storage.client:
        app.storage.client["themes"] = ThemeManager.per_browser(reset_invalid=True)
    return app.storage.client["themes"]


def root() -> None:
    """The whole app: a header, a drawer listing the elements, and their pages in ui.sub_pages."""
    from nicegui import ui

    from .registry import Entry, discover

    entries = discover()
    by_route = {e.route: e for e in entries}

    def welcome() -> None:
        ui.label("tgzr.libs.nice").classes("text-h4")
        ui.markdown(
            "Custom NiceGUI elements, components and tools.\n\n"
            "Pick an element in the left drawer to see it live, with help for developers."
        )
        if not entries:
            ui.label("No element found.").classes("text-grey")

    async def element_page(module_path: str, name: str) -> None:
        entry: Entry | None = by_route.get(f"/{module_path}/{name}")
        if entry is None:
            ui.label(f"Unknown element: {module_path}.{name}").classes("text-negative")
            return
        ui.label(entry.name).classes("text-h4")
        ui.code(entry.import_line, language="python").classes("w-full")
        with ui.card().classes("w-full"):
            if entry.demo is not None:
                result = entry.demo()
                if inspect.isawaitable(result):  # an async demo, e.g. one that fetches from a backend
                    await result
            else:
                ui.label("No demo yet.").classes("text-grey")
        ui.markdown(entry.help or f"```\n{entry.doc or 'No help yet.'}\n```").classes("w-full")

    from tgzr.libs.nice.tools.themes import ThemeSwitcher

    themes = page_themes()
    themes.apply()

    with ui.header(elevated=True).classes("items-center"):
        ui.button(icon="menu", on_click=lambda: drawer.toggle()).props("flat color=white")
        ui.link("tgzr.libs.nice demo", "/").classes("text-h6 text-white no-underline")
        ui.space()
        ThemeSwitcher(themes, on_edit=lambda: ui.navigate.to("/tools.themes/ThemeEditor")).props("color=white")
    with ui.left_drawer(value=True, elevated=True) as drawer:  # Quasar colors it for light and dark
        groups: dict[str, dict[str, list[Entry]]] = {}
        for entry in entries:
            groups.setdefault(entry.group, {}).setdefault(entry.module_path, []).append(entry)
        for group, modules in groups.items():
            with ui.expansion(group, value=True).classes("w-full").props("dense"):
                for module_path, module_entries in modules.items():
                    ui.label(module_path).classes("text-caption text-grey-7 q-mt-sm")
                    with ui.list().props("dense").classes("w-full"):
                        for entry in module_entries:
                            item = ui.item(entry.name, on_click=lambda e=entry: ui.navigate.to(e.route))
                            item.props("clickable").tooltip(entry.summary)
    ui.sub_pages({"/": welcome, "/{module_path}/{name}": element_page}).classes("w-full")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tgzr.libs.nice.demo", description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8081, help="default: 8081")
    parser.add_argument("--no-show", action="store_true", help="do not open a browser tab")
    args = parser.parse_args(argv)
    try:
        from nicegui import ui
    except ImportError:
        print("The demo needs NiceGUI: install tgzr.libs.nice[demo]", file=sys.stderr)
        return 1
    ui.run(
        root,
        title="tgzr.libs.nice demo",
        host=args.host,
        port=args.port,
        show=not args.no_show,
        reload=False,
        storage_secret=DEMO_STORAGE_SECRET,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
