"""Demos of tgzr.libs.nice.tools.themes, on the demo app's own ThemeManager (see ``page_themes`` in the app)."""

from __future__ import annotations

import json

from nicegui import ui
from tgzr.libs.nice.demo.app import page_themes
from tgzr.libs.nice.tools.themes import ThemeEditor, ThemePreview, ThemeSwitcher


def demo_ThemeSwitcher() -> None:  # noqa: N802
    themes = page_themes()
    with ui.row().classes("items-center"):
        ThemeSwitcher(themes)
        ui.label("← the same switcher as in the header: pick a theme and a mode")
    ui.label("The config the app stores (updated on each change):").classes("text-subtitle2")
    code = ui.code(json.dumps(themes.config, indent=2), language="json").classes("w-full")
    ui.timer(1.0, lambda: code.set_content(json.dumps(themes.config, indent=2)))


def demo_ThemePreview() -> None:  # noqa: N802
    ThemePreview()


def demo_ThemeEditor() -> None:  # noqa: N802
    ThemeEditor(page_themes())
