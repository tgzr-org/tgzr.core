"""Theme UI: ThemeSwitcher (header button), ThemePreview (sample elements) and ThemeEditor."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from nicegui import events, ui
from pydantic import ValidationError
from tgzr.libs.nice.controls.pydantic_ui import FieldFactory, PydanticForm

from .manager import ThemeError, ThemeHandle, ThemeManager
from .model import NAME_MAX_LENGTH, Theme

MODE_ICONS = {"auto": "brightness_auto", "light": "light_mode", "dark": "dark_mode"}


class ThemeSwitcher(ui.button):
    """A button with a menu to pick the theme and the light / dark / auto mode.

    :param manager: the ThemeManager
    :param on_edit: if given, the menu has an "Edit themes…" entry that calls it (e.g. to open the editor)
    """

    def __init__(self, manager: ThemeManager, *, on_edit: Callable[[], Any] | None = None) -> None:
        super().__init__(icon="palette", on_click=self._rebuild, color="secondary")
        self.props("flat round")
        self.tooltip("Theme")
        self.manager = manager
        self._on_edit = on_edit
        with self:
            self.menu = ui.menu().props("auto-close=false")
        self._rebuild()

    def _rebuild(self) -> None:
        self.menu.clear()
        with self.menu, ui.column().classes("q-pa-sm gap-1"):
            ui.label("Theme").classes("text-caption text-grey-7")
            with ui.list().props("dense").classes("w-full"):
                for name in self.manager.themes:
                    with ui.item(on_click=lambda n=name: self._select(n)).props("clickable"):
                        with ui.item_section().props("avatar"):
                            ui.icon("check" if name == self.manager.current.name else "", color="primary").classes(
                                "w-6"
                            )
                        ui.item_section(name)
            ui.separator()
            ui.label("Mode").classes("text-caption text-grey-7")
            ui.toggle(
                {mode: mode.capitalize() for mode in MODE_ICONS},
                value=self.manager.mode,
                on_change=lambda e: self.manager.set_mode(e.value),
            ).props("dense no-caps")
            if self._on_edit is not None:
                ui.separator()
                ui.button("Edit themes…", icon="edit", on_click=self._edit).props("flat dense no-caps")

    def _select(self, name: str) -> None:
        self.manager.select(name)
        self._rebuild()

    def _edit(self) -> None:
        self.menu.close()
        assert self._on_edit is not None
        self._on_edit()


class ThemePreview(ui.column):
    """A sample of common elements, to judge a theme (brand colors, inputs, cards, a table, a menu, a dialog…)."""

    def __init__(self) -> None:
        super().__init__()
        self.classes("w-full")
        with self:
            ui.label("Heading").classes("text-h5")
            ui.label("Body text, in the theme font and size.").classes("text-body1")
            with ui.row().classes("items-center"):
                for color in ("primary", "secondary", "accent", "positive", "negative", "info", "warning"):
                    ui.button(color, color=color).props("no-caps")
            with ui.row().classes("items-center"):
                ui.button("Flat", color="primary").props("flat")
                ui.button("Outline", color="primary").props("outline")
                ui.button(icon="favorite", color="accent").props("round")
                ui.chip("chip", icon="label", color="secondary")
                ui.badge("badge", color="negative")
            with ui.card().classes("w-full"):
                ui.label("Card").classes("text-h6")
                with ui.row().classes("w-full items-center"):
                    ui.input("Input", value="text").props("outlined dense")
                    ui.select(["one", "two", "three"], label="Select", value="two").classes("w-32")
                    ui.switch("Switch", value=True)
                    ui.checkbox("Checkbox", value=True)
                ui.slider(min=0, max=100, value=40)
                ui.linear_progress(value=0.6, show_value=False)
            ui.table(
                columns=[
                    {"name": "name", "label": "Name", "field": "name", "align": "left"},
                    {"name": "status", "label": "Status", "field": "status", "align": "left"},
                ],
                rows=[{"name": "layout", "status": "done"}, {"name": "animation", "status": "wip"}],
                row_key="name",
            ).classes("w-full").props("dense")
            with ui.row().classes("items-center"):
                with ui.button("Menu", icon="menu", color="primary").props("no-caps"):
                    with ui.menu() as self.menu:
                        for icon, label in (("edit", "Edit"), ("content_copy", "Duplicate"), ("share", "Share")):
                            with ui.menu_item(on_click=lambda: None):
                                with ui.item_section().props("avatar"):
                                    ui.icon(icon)
                                ui.item_section(label)
                        ui.separator()
                        with ui.menu_item(on_click=lambda: None).props("disable"):
                            with ui.item_section().props("avatar"):
                                ui.icon("delete")
                            ui.item_section("Disabled")
                with ui.dialog() as self.dialog, ui.card().classes("w-96"):
                    ui.label("Dialog").classes("text-h6")
                    ui.label("A card in a dialog, over the page.").classes("text-body2")
                    ui.input("Input", value="text").props("outlined dense").classes("w-full")
                    with ui.row().classes("w-full justify-end"):
                        ui.button("Cancel", on_click=self.dialog.close).props("flat")
                        ui.button("OK", on_click=self.dialog.close)
                ui.button("Dialog", icon="open_in_new", on_click=self.dialog.open, color="primary").props(
                    "outline no-caps"
                )
            with ui.row():
                for kind in ("positive", "negative", "info", "warning"):
                    ui.button(f"Notify {kind}", on_click=lambda k=kind: ui.notify(f"A {k} message", type=k)).props(
                        "flat dense no-caps"
                    )


class ThemeEditor(ui.column):
    """Create, edit, rename, duplicate, delete, import and export themes, with a live preview on this page.

    Changes are previewed on this page only until Save; Save stores the theme in the manager (whose
    ``on_change`` lets the app store the config). Built-in themes are read-only: change the name to save a copy.

    :param manager: the ThemeManager (``manager.apply()`` must have been called on this page, or it is called)
    :param preview: show a ThemePreview next to the form
    """

    def __init__(self, manager: ThemeManager, *, preview: bool = True) -> None:
        super().__init__()
        self.classes("w-full")
        self.manager = manager
        self.handle: ThemeHandle = manager.handle() or manager.apply()
        self.factory = FieldFactory.default()
        self.form: PydanticForm[Theme] | None = None
        self.editing = manager.current.name
        with self:
            with ui.row().classes("w-full items-center"):
                self.picker = ui.select(
                    list(manager.themes), label="Theme", value=self.editing, on_change=self._picked
                ).classes("w-56")
                ui.button("Use", icon="check_circle", on_click=self._use).props("flat dense no-caps").tooltip(
                    "Make it the current theme"
                )
                ui.button("Duplicate", icon="content_copy", on_click=self._duplicate).props("flat dense no-caps")
                self.rename_button = ui.button("Rename", icon="drive_file_rename_outline", on_click=self._rename).props(
                    "flat dense no-caps"
                )
                self.delete_button = ui.button("Delete", icon="delete", on_click=self._delete).props(
                    "flat dense no-caps color=negative"
                )
                ui.button("Export", icon="download", on_click=self._export).props("flat dense no-caps")
                with ui.button("Import", icon="upload").props("flat dense no-caps"):
                    with ui.menu():
                        ui.upload(label="Theme JSON", auto_upload=True, on_upload=self._import).props(
                            "accept=.json flat"
                        )
            with ui.row().classes("w-full items-start no-wrap"):
                with ui.column().classes("col"):
                    self.notice = ui.label().classes("text-caption text-grey-7")
                    self.form_area = ui.column().classes("w-full")
                    with ui.row():
                        ui.button("Save", icon="save", on_click=self._save)
                        ui.button("Discard", on_click=lambda: self.edit(self.editing)).props("flat")
                if preview:
                    with ui.column().classes("col"):
                        ThemePreview()
        self.edit(self.editing)

    # -- editing -----------------------------------------------------------------------------

    def _picked(self, e: events.ValueChangeEventArguments) -> None:
        if e.value is not None and e.value != self.editing:  # not when the picker follows a rename
            self.edit(e.value)

    def edit(self, name: str) -> None:
        """Load theme ``name`` in the form (dropping unsaved changes) and preview it."""
        theme = self.manager.themes[name]
        self.editing = name
        if self.picker.value != name:
            self.picker.set_value(name)
        builtin = self.manager.is_builtin(name)
        self.notice.text = (
            "Read-only theme (built in, or from an installed package). Change its name and Save to make a copy."
            if builtin
            else "Your theme."
        )
        self.delete_button.set_enabled(not builtin)
        self.rename_button.set_enabled(not builtin)
        self.form_area.clear()
        with self.form_area:
            self.form = PydanticForm(theme, factory=self.factory, show_submit=False, on_change=self._changed)
        self.handle.preview(theme)

    def _changed(self, form: PydanticForm[Theme]) -> None:
        try:
            theme = Theme.model_validate(form.data)
        except ValidationError:
            return  # keep the last valid preview while the user types
        self.handle.preview(theme)

    def _save(self) -> None:
        assert self.form is not None
        theme = self.form.validate()
        if theme is None:
            return
        try:
            replace = None if self.manager.is_builtin(self.editing) else self.editing
            self.manager.save(theme, replace=replace)
        except ThemeError as e:
            ui.notify(str(e), type="negative")
            return
        self._refresh_picker()
        self.edit(theme.name)
        ui.notify(f"Saved {theme.name}", type="positive")

    def _use(self) -> None:
        self.manager.select(self.editing)
        self.handle.preview(None)
        ui.notify(f"{self.editing} is the current theme")

    async def _duplicate(self) -> None:
        name = await self.ask_name(f"Duplicate {self.editing}", self.manager.unique_name(f"{self.editing} Copy"))
        if name is None:
            return
        theme = self.manager.duplicate(self.editing, name)
        self._refresh_picker()
        self.edit(theme.name)

    async def _rename(self) -> None:
        old = self.editing
        name = await self.ask_name(f"Rename {old}", old, current=old)
        if name is None or name == old:
            return
        self.manager.rename(old, name)
        self.editing = name
        self._refresh_picker()  # follows self.editing, without reloading the form: unsaved changes are kept
        assert self.form is not None
        self.form.field_uis["name"].set_value(name)
        ui.notify(f"Renamed {old} to {name}")

    async def ask_name(self, title: str, default: str, *, current: str | None = None) -> str | None:
        """Ask for a theme name in a dialog: the name, or None if cancelled.

        ``current``: the theme's present name, accepted although a theme has it (renaming to the same name).
        """
        max_length = NAME_MAX_LENGTH

        def error(value: str | None) -> str | None:
            value = (value or "").strip()
            if not value:
                return "Give the theme a name"
            if len(value) > max_length:
                return f"At most {max_length} characters"
            if value in self.manager.themes and value != current:
                return "A theme has this name already"
            return None

        with ui.dialog() as dialog, ui.card().classes("w-96"):
            ui.label(title).classes("text-h6")
            self.name_input = ui.input("Name", value=default, validation=error).classes("w-full").props("autofocus")

            def ok() -> None:
                if self.name_input.validate():
                    dialog.submit(self.name_input.value.strip())

            self.name_input.on("keydown.enter", ok)
            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
                ui.button("OK", on_click=ok)
        result = await dialog
        dialog.delete()
        return result

    def _delete(self) -> None:
        name = self.editing
        self.manager.delete(name)
        self._refresh_picker()
        self.edit(self.manager.current.name)
        ui.notify(f"Deleted {name}")

    def _export(self) -> None:
        theme = self.manager.themes[self.editing]
        ui.download.content(
            json.dumps(theme.model_dump(mode="json"), indent=2), f"{theme.name}.json", "application/json"
        )

    async def _import(self, e: events.UploadEventArguments) -> None:
        try:
            theme = Theme.model_validate_json(await e.file.text())
            if theme.name in self.manager.themes:
                raise ThemeError(f"a theme named {theme.name!r} already exists")
            self.manager.save(theme)
        except (ValidationError, ThemeError) as error:
            ui.notify(f"Import failed: {error}", type="negative", multi_line=True)
            return
        self._refresh_picker()
        self.edit(theme.name)
        ui.notify(f"Imported {theme.name}", type="positive")

    def _refresh_picker(self) -> None:
        self.picker.set_options(
            list(self.manager.themes),
            value=self.editing if self.editing in self.manager.themes else self.manager.current.name,
        )
