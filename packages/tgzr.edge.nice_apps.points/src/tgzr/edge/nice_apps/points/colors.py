"""The colors of the streak, the boosts and the trust, the same everywhere (other apps too).

They are the three lights of the TGZR logo, which shine white together: magenta, yellow, cyan, seen
through (:data:`OPACITY`), which is easier on the eyes.
``color(name)`` is the light itself, for fills and on dark; ``ink(name)`` is for text and icons on
the theme's own surfaces: the same light in dark mode, a darker one in light mode, where yellow on
white could not be read. Points of another kind have the theme's primary color.
"""

from __future__ import annotations

from nicegui import ui

STREAK, BOOST, TRUST = "streak", "boost", "trust"
LIGHTS = {STREAK: "#ff00ff", BOOST: "#ffff00", TRUST: "#00ffff"}
OPACITY = 0.7
_SEEN = {name: f"{light}{round(OPACITY * 255):02x}" for name, light in LIGHTS.items()}
_ON_WHITE = {STREAK: "#c400c4", BOOST: "#8f7a00", TRUST: "#007f8a"}


def _vars(prefix: str, colors: dict[str, str]) -> str:
    return " ".join(f"--{prefix}-{name}: {value};" for name, value in colors.items())


CSS = f"""
:root {{ {_vars("points", _SEEN)} {_vars("points-ink", _SEEN)} }}
body.body--light {{ {_vars("points-ink", _ON_WHITE)} }}
"""


def ensure_colors() -> None:
    """The page knows the colors; call it before using them."""
    client = ui.context.client
    if not getattr(client, "_points_colors", False):
        ui.add_css(CSS)
        client._points_colors = True  # type: ignore[attr-defined]


def color(name: str) -> str:
    return f"var(--points-{name})" if name in LIGHTS else "var(--q-primary)"


def ink(name: str) -> str:
    return f"var(--points-ink-{name})" if name in LIGHTS else "var(--q-primary)"


def _soft(light: str) -> str:
    """Effects take opaque colors: as seen through on white."""
    parts = (int(light[i : i + 2], 16) for i in (1, 3, 5))
    return "#" + "".join(f"{round(255 - (255 - part) * OPACITY):02x}" for part in parts)


def lights(*names: str) -> list[str]:
    """Those of ``names`` that have a light, for effects (``juice``); all three without any."""
    return [_soft(LIGHTS[n]) for n in names if n in LIGHTS] or [_soft(light) for light in LIGHTS.values()]


def fill(button: ui.button, name: str) -> ui.button:
    """``button`` in the color of ``name``, with a text that can be read on it."""
    if name in LIGHTS:
        button.props("text-color=black").style(f"background-color: {color(name)} !important")
    return button
