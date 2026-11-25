"""Startup hooks: who waits for the window to be on screen.

The first-run launcher (tgzr.edge.bootstrap) keeps its splash until :func:`shown`, which
:func:`tgzr.edge.desktop.window.run_window` calls once the window is shown. Run by itself, the
desktop has no callbacks and this does nothing.
"""

from __future__ import annotations

from collections.abc import Callable

__all__ = ["shown", "when_shown"]

_callbacks: list[Callable[[], object]] = []


def when_shown(callback: Callable[[], object]) -> None:
    """Call ``callback`` once, when the desktop window is first shown."""
    _callbacks.append(callback)


def shown() -> None:
    """The window is on screen: run (and forget) the callbacks; their errors are ignored."""
    while _callbacks:
        try:
            _callbacks.pop(0)()
        except Exception:  # noqa: BLE001, S112 - a closing splash never stops the desktop
            continue
