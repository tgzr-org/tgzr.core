"""Colored choices: a dot of a color, and a select whose options each show their color.

A color is anything NiceGUI's ``color=`` takes: a Quasar color name (``blue``, ``green-7``,
``primary``), a Tailwind one (``emerald-500``) or CSS (``#33aa55``); None: no color (the
text's)::

    color_dot("green-7")
    ColorSelect({"todo": ("To do", "grey"), "done": ("Done", "green")}, value="todo", label="Status")
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from nicegui import ui
from nicegui.elements.mixins.color_elements import QUASAR_COLORS, TAILWIND_COLORS

__all__ = ["ColorSelect", "color_dot"]

DOT = "circle"


def color_dot(color: str | None, size: str = "0.75rem") -> ui.icon:
    """A round dot of ``color`` (None: hidden, keeping its room)."""
    dot = ui.icon(DOT, size=size, color=color)
    if color is None:
        dot.classes("invisible")
    return dot


def _parts(color: str | None) -> tuple[str | None, str, str]:
    """A ``q-icon``'s color prop, class and style for ``color``, as NiceGUI's ``color=``."""
    if not color:
        return None, "invisible", ""
    if color in QUASAR_COLORS:
        return color, "", ""
    if color in TAILWIND_COLORS:
        return None, f"text-{color}", ""
    return None, "", f"color: {color}"


def _js(value: Any) -> str:
    """``value`` as a JavaScript literal safe in a single-quoted template attribute."""
    text = json.dumps(value)
    for c, escaped in (("'", "\\u0027"), ("<", "\\u003c"), (">", "\\u003e"), ("&", "\\u0026")):
        text = text.replace(c, escaped)
    return text


class ColorSelect(ui.select):
    """A select of ``{value: (label, color)}``: each option shows its color's dot, and so does
    the field for the chosen one."""

    def __init__(
        self,
        options: Mapping[str, tuple[str, str | None]],
        *,
        value: str | None = None,
        label: str | None = None,
        on_change: Any = None,
    ) -> None:
        self._colors = {v: color for v, (_label, color) in options.items()}
        super().__init__({v: text for v, (text, _color) in options.items()}, value=value, label=label)
        parts = [_parts(self._colors[v]) for v in options]
        props, classes, styles = ([p[i] for p in parts] for i in range(3))
        self.add_slot(
            "option",
            '<q-item v-bind="props.itemProps">'
            '<q-item-section avatar style="min-width: 0">'
            f"<q-icon name='{DOT}' size='0.75rem' :color='{_js(props)}[props.index]'"
            f" :class='{_js(classes)}[props.index]' :style='{_js(styles)}[props.index]' />"
            "</q-item-section>"
            "<q-item-section><q-item-label>{{ props.opt.label }}</q-item-label></q-item-section>"
            "</q-item>",
        )
        with self.add_slot("prepend"):
            self._dot = color_dot(None)
        self._show()
        self.on_value_change(lambda _e: self._show())
        if on_change is not None:
            self.on_value_change(on_change)

    def _show(self) -> None:
        color = self._colors.get(self.value) if self.value is not None else None
        self._dot.set_text_color(color)
        hidden = "invisible" in self._dot.classes
        if color is None and not hidden:
            self._dot.classes("invisible")
        elif color is not None and hidden:
            self._dot.classes(remove="invisible")
