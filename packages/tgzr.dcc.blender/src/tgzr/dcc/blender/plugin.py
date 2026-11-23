"""``BlenderPlugin`` and the context Blender plugins get (dcc.md "Blender")."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from tgzr.dcc.core.plugins import DccPlugin
from tgzr.dcc.core.runtime import DccContext

__all__ = ["BlenderContext", "BlenderPlugin"]


@dataclass
class BlenderContext(DccContext):
    """``ctx.menu(label, operator)`` adds to the TGZR menu; ``ctx.register_class(cls)``
    registers a bpy class, unregistered automatically with its plugin."""

    def register_class(self, cls: type[Any]) -> type[Any]:
        import bpy  # pyright: ignore[reportMissingImports]

        bpy.utils.register_class(cls)

        def undo() -> None:
            if getattr(cls, "is_registered", True):
                bpy.utils.unregister_class(cls)

        self.add_cleanup(undo)
        return cls


class BlenderPlugin(DccPlugin):
    """Base class of the plugins in the ``tgzr.dcc.blender.plugins`` entry point group.
    ``register(ctx)`` receives a :class:`BlenderContext`."""
