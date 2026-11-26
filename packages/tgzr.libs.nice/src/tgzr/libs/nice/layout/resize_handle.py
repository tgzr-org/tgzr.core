"""``resize_handle``: drag an element's edge to change its width.

A thin strip on one edge of its parent (or of the closest ancestor matching
``target``): while the mouse drags it, the browser changes that element's width
at once; on release the final width goes to the server, clamped, where
``on_resize`` applies it for good (a column's style, a drawer's ``width`` prop).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Literal

from nicegui import ui

__all__ = ["resize_handle"]

# Follows the mouse on the target's width, then emits the final width.
_DRAG = """(e) => {
  e.preventDefault();
  const el = TARGET ? e.target.closest(TARGET) : e.target.parentElement;
  if (!el) return;
  const x0 = e.clientX, w0 = el.offsetWidth, sign = SIGN;
  const clamp = (w) => Math.min(MAX, Math.max(MIN, w));
  const move = (m) => { el.style.width = clamp(w0 + sign * (m.clientX - x0)) + 'px'; };
  const up = (m) => {
    document.removeEventListener('mousemove', move);
    document.removeEventListener('mouseup', up);
    emit(clamp(w0 + sign * (m.clientX - x0)));
  };
  document.addEventListener('mousemove', move);
  document.addEventListener('mouseup', up);
}"""


def resize_handle(
    on_resize: Callable[[int], Any],
    *,
    edge: Literal["left", "right"] = "right",
    target: str | None = None,
    min_width: int = 120,
    max_width: int = 4000,
) -> ui.element:
    """A drag handle on the ``edge`` of its parent (or of the closest ancestor matching the
    CSS selector ``target``, e.g. ``".q-drawer"``). Dragging changes that element's width
    in the browser; on release ``on_resize(width)`` is called with the width, between
    ``min_width`` and ``max_width``. ``edge="left"`` is for an element anchored on the
    right (a right drawer): dragging left widens it.

    The parent (or target) must be positioned (``relative``, ``absolute``...): the handle
    is ``absolute`` on its edge, the full height."""
    js = (
        _DRAG.replace("TARGET", json.dumps(target))
        .replace("SIGN", "-1" if edge == "left" else "1")
        .replace("MIN", str(int(min_width)))
        .replace("MAX", str(int(max_width)))
    )

    def resized(e: Any) -> None:
        width = e.args
        if isinstance(width, int | float) and not isinstance(width, bool):
            on_resize(max(min_width, min(max_width, int(width))))

    return (
        ui.element("div")
        .classes(f"tgzr-resize-handle absolute top-0 {edge}-0 h-full w-1.5 cursor-col-resize z-10")
        .on("mousedown", resized, js_handler=js)
    )
