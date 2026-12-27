"""Festive effects for a page: fireworks, party poppers, a wave through the page's
tiles, bursts and bounces on any element.

One :class:`Juice` per page draws the particles on a canvas over the whole
window (above dialogs, under notifications) and springs the page's elements.
Nothing it draws takes a click. Get the page's one with :func:`juice`::

    from tgzr.libs.nice.tools.juice import juice

    juice().fireworks()
    juice().wave(origin=clock, targets="[data-tile]")
    juice().bounce(checkbox)
    juice().burst(checkbox, "sparks")

With reduced motion (the system's setting, unless ``reduced`` says otherwise)
every effect is a short glow instead.
"""

from __future__ import annotations

import re
import weakref
from collections.abc import Iterable
from typing import Literal

from nicegui import Client, context, ui

__all__ = ["BURSTS", "Burst", "Juice", "juice"]

Burst = Literal["sparks", "stars", "popper"]
BURSTS: tuple[str, ...] = ("sparks", "stars", "popper")

_HEX = re.compile(r"#[0-9a-fA-F]{6}")
_PAGES: weakref.WeakKeyDictionary[Client, Juice] = weakref.WeakKeyDictionary()


class Juice(ui.element, component="juice.js"):
    """Festive effects on this page (use :func:`juice` for the page's one).

    :param reduced: ``True``: only short glows; ``False``: full effects; ``None`` (default): follow
        the system's reduced motion setting.
    """

    def __init__(self, *, reduced: bool | None = None) -> None:
        super().__init__()
        self.reduced = reduced

    @property
    def reduced(self) -> bool | None:
        return self._props.get("reduced")

    @reduced.setter
    def reduced(self, value: bool | None) -> None:
        if value is None:
            self._props.pop("reduced", None)
        else:
            self._props["reduced"] = bool(value)
        self.update()

    def fireworks(self, rockets: int = 3) -> None:
        """Rockets rise from the bottom of the window and burst (1 to 5)."""
        if not 1 <= rockets <= 5:
            raise ValueError("fireworks: from 1 to 5 rockets")
        self.run_method("fireworks", rockets)

    def poppers(self) -> None:
        """Two party poppers fire ribbons and shiny bits from the bottom corners."""
        self.run_method("poppers")

    def wave(self, origin: ui.element, targets: str | Iterable[ui.element]) -> None:
        """A ring spreads from ``origin``: each target hops as it passes, with a shine, then stars
        fall from ``origin``. ``targets``: elements, or a CSS selector (``"[data-tile]"``)."""
        self.run_method("wave", origin.id, targets if isinstance(targets, str) else [t.id for t in targets])

    def burst(self, element: ui.element, kind: Burst = "sparks", size: float = 1.0, colors: Iterable[str] = ()) -> None:
        """A small burst from ``element``: ``sparks`` (a little firework), ``stars`` or ``popper``.
        ``colors`` (``"#rrggbb"``): in these only; without, the festive ones."""
        if kind not in BURSTS:
            raise ValueError(f"burst: {kind!r} is not one of {', '.join(BURSTS)}")
        found = list(colors)
        if wrong := [c for c in found if not _HEX.fullmatch(c)]:
            raise ValueError(f"burst: colors are #rrggbb, not {', '.join(wrong)}")
        self.run_method("burst", element.id, kind, float(size), *([found] if found else []))

    def bounce(self, element: ui.element, strength: float = 1.0) -> None:
        """Squash and stretch ``element``, springing back (a checkbox, a button)."""
        self.run_method("bounce", element.id, float(strength))

    def hop(self, element: ui.element, strength: float = 1.0) -> None:
        """``element`` jumps and lands with a shine (a row, a card)."""
        self.run_method("hop", element.id, float(strength))

    def squash(self, element: ui.element, strength: float = 1.0) -> None:
        """``element`` squashes, as before a launch (call it just before another effect)."""
        self.run_method("squash", element.id, float(strength))


def juice() -> Juice:
    """The current page's :class:`Juice`, made on first use (in the page's layout, so that
    refreshing a part of the page leaves it)."""
    client = context.client
    found = _PAGES.get(client)
    if found is None or found.is_deleted:
        with client.layout:
            found = Juice()
        _PAGES[client] = found
    return found
