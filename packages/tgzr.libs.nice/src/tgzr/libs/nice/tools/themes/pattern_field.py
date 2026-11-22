"""PatternField: pick a built-in background pattern or upload an SVG (a pydantic_ui FieldUI)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from nicegui import events, ui
from tgzr.libs.nice.controls.pydantic_ui import FieldOptions, FieldSpec, FieldUI

from .svg import SvgError, builtin_patterns, data_uri, resolve_pattern, sanitize_svg

CUSTOM = "__custom__"


def preview_style(pattern: str, size: str = "3rem") -> dict[str, str]:
    """The style (a dict: a data URI holds a ";", which NiceGUI's style strings would split) of a small square
    showing ``pattern`` in the current text color."""
    style = {
        "width": size,
        "height": size,
        "flex": "none",
        "border": "1px solid rgba(128, 128, 128, 0.4)",
        "border-radius": "4px",
    }
    svg = resolve_pattern(pattern)
    if svg is not None:
        uri = f'url("{data_uri(svg)}")'
        style.update(
            {
                "background-color": "currentColor",
                "opacity": "0.7",
                "-webkit-mask-image": uri,
                "mask-image": uri,
                "-webkit-mask-repeat": "repeat",
                "mask-repeat": "repeat",
            }
        )
    return style


def _swatch(pattern: str, size: str = "3rem") -> ui.element:
    element = ui.element()
    element.style.update(preview_style(pattern, size))
    return element


class PatternField(FieldUI):
    """A pattern: "" (none), a built-in pattern name, or an uploaded SVG (sanitized)."""

    @dataclass(frozen=True)
    class Options(FieldOptions):
        pass

    def build_input(self, value: Any) -> None:
        self._custom: str | None = value if value and value not in builtin_patterns() else None
        with ui.row().classes("w-full items-center no-wrap"):
            self.select = ui.select(
                self._options(),
                label=self.spec.label,
                value=CUSTOM if self._custom else (value or ""),
                on_change=self._picked,
            ).classes("col")
            self.swatch = _swatch(self._value())
            with ui.button(icon="upload").props("flat round dense").tooltip("Upload an SVG pattern"):
                with ui.menu():
                    ui.upload(label="SVG pattern", auto_upload=True, on_upload=self._upload).props("accept=.svg flat")
        self.apply_ui(self.select)

    def _options(self) -> dict[str, str]:
        options = {"": "None", **{name: name.capitalize() for name in builtin_patterns()}}
        if self._custom:
            options[CUSTOM] = "Custom (uploaded)"
        return options

    def _value(self) -> str:
        return self._custom if self.select.value == CUSTOM and self._custom else (self.select.value or "")

    def _picked(self) -> None:
        self.swatch.style.clear()
        self.swatch.style.update(preview_style(self._value()))
        self.changed()

    async def _upload(self, e: events.UploadEventArguments) -> None:
        try:
            svg = sanitize_svg(await e.file.text())
        except (SvgError, UnicodeDecodeError) as error:
            ui.notify(f"Cannot use this SVG: {error}", type="negative")
            return
        self.set_custom(svg)

    def set_custom(self, svg: str) -> None:
        """Use the (already sanitized) SVG ``svg`` as the pattern."""
        self._custom = svg
        self.select.set_options(self._options(), value=CUSTOM)
        self._picked()

    def get_value(self) -> Any:
        return self._value()

    def set_value(self, value: Any) -> None:
        if value and value not in builtin_patterns():
            self.set_custom(value)
        else:
            self.select.set_value(value or "")

    def format(self, value: Any) -> str:
        if not value:
            return "None"
        return value.capitalize() if value in builtin_patterns() else "Custom (uploaded)"

    def build_display(self, value: Any) -> None:
        with ui.row().classes("items-center gap-2") as row:
            _swatch(value or "", "1.5rem")
            ui.label(self.format(value))
        self.apply_ui(row, describe=False)

    @classmethod
    def matches(cls, spec: FieldSpec) -> bool:
        return False
