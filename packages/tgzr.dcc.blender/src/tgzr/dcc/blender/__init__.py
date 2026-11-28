"""``tgzr.dcc.blender``: tgzr inside Blender 5.3 (dcc.md "Blender", V3-D34).

The bootstrap imports this module inside Blender (``tgzr.dcc.core.runtime.start``):
``install`` registers the built-in TGZR add-on (top-bar **TGZR** menu, the
``tgzr_context`` scene property written on save and checked on load), then the
plugins of ``tgzr.dcc.blender.plugins`` are loaded. The agent only uses
:mod:`.descriptor`; nothing imports ``bpy`` until ``install`` runs.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from ._version import __version__
from .plugin import BlenderContext, BlenderPlugin

if TYPE_CHECKING:
    from tgzr.dcc.core.runtime import DccRuntime

__all__ = [
    "CONTEXT_CLASS",
    "PLUGIN_BASE",
    "BlenderContext",
    "BlenderPlugin",
    "__version__",
    "exit",
    "install",
    "is_background",
    "schedule",
    "uninstall",
]

CONTEXT_CLASS = BlenderContext
PLUGIN_BASE = BlenderPlugin


def install(rt: DccRuntime) -> None:
    from . import integration

    integration.install(rt)


def refresh(rt: DccRuntime) -> None:
    from . import integration

    integration.refresh(rt)


def uninstall(rt: DccRuntime) -> None:
    from . import integration

    integration.uninstall(rt)


# -- entry points (V3-D52) ---------------------------------------------------------------


def is_background() -> bool:
    import bpy  # pyright: ignore[reportMissingImports]

    return bool(bpy.app.background)


def schedule(fn: Callable[[], object]) -> None:
    """GUI mode: run ``fn`` once Blender's window is up (a one-shot timer), so
    operators that need a window work."""
    import bpy  # pyright: ignore[reportMissingImports]

    def once() -> None:
        fn()
        return None  # do not repeat

    bpy.app.timers.register(once, first_interval=0.5)


def exit(rt: DccRuntime, code: int) -> None:  # noqa: A001 - the integration hook's name (V3-D52)
    """Background mode: end Blender with the entry's exit code (``sys.exit`` from a
    ``--python`` script ends Blender with that code)."""
    import sys

    sys.stdout.flush()
    sys.stderr.flush()
    sys.exit(code)
