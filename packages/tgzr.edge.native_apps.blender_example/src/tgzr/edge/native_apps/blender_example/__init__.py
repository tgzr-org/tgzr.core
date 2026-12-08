"""An example of tools inside Blender for Native Apps (V3-D61).

A package in Blender's environment (the entity's settings require it, or a developer adds its
folder as an editable package) declares a **startup hook**; the Blender plugin's startup script
calls it once Blender has started::

    [project.entry-points."tgzr.native_apps.blender.startup"]
    hello_tgzr = "tgzr.edge.native_apps.blender_example:register"

This one adds:

- a **Hello TGZR** menu in the top bar, with a **Hello** command;
- a **Hello TGZR** tab in the 3D viewport's side panel (N), with a **Hello** button.

Both run the same operator: a text object reading "world" in the current scene.

``bpy`` is imported inside the functions only: the package imports outside Blender too (tests,
tools reading its entry points). Blender's own Python runs it: Python 3.10 syntax at most.
"""

from __future__ import annotations

from typing import Any

try:
    from ._version import __version__
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"

__all__ = ["OPERATOR", "TEXT", "add_hello_text", "register", "unregister"]

OPERATOR = "tgzr_hello.hello"  # bpy.ops.tgzr_hello.hello()
TEXT = "world"

_classes: list[Any] = []
_menu_draw: list[Any] = []


def add_hello_text(context: Any) -> Any:
    """A text object reading :data:`TEXT` at the 3D cursor, in the active collection; selected
    and active. Data API only, so it also works in background mode."""
    import bpy  # pyright: ignore[reportMissingImports]  # only inside Blender

    curve = bpy.data.curves.new("Hello", type="FONT")
    curve.body = TEXT
    obj = bpy.data.objects.new("Hello", curve)
    obj.location = context.scene.cursor.location
    context.collection.objects.link(obj)
    for other in context.view_layer.objects:
        other.select_set(False)
    obj.select_set(True)
    context.view_layer.objects.active = obj
    return obj


def _build_classes() -> list[Any]:
    import bpy  # pyright: ignore[reportMissingImports]  # only inside Blender

    class TGZR_HELLO_OT_hello(bpy.types.Operator):
        """Add a text object reading "world" to the scene"""

        bl_idname = OPERATOR
        bl_label = "Hello"
        bl_options = {"REGISTER", "UNDO"}

        def execute(self, context: Any) -> set[str]:
            obj = add_hello_text(context)
            self.report({"INFO"}, f"Hello TGZR: added {obj.name}")
            return {"FINISHED"}

    class TGZR_HELLO_MT_menu(bpy.types.Menu):
        bl_idname = "TGZR_HELLO_MT_menu"
        bl_label = "Hello TGZR"

        def draw(self, context: Any) -> None:
            self.layout.operator(OPERATOR, text="Hello", icon="FONT_DATA")

    class TGZR_HELLO_PT_panel(bpy.types.Panel):
        bl_idname = "TGZR_HELLO_PT_panel"
        bl_label = "Hello TGZR"
        bl_space_type = "VIEW_3D"
        bl_region_type = "UI"
        bl_category = "Hello TGZR"  # the side panel's tab

        def draw(self, context: Any) -> None:
            self.layout.operator(OPERATOR, text="Hello", icon="FONT_DATA")

    return [TGZR_HELLO_OT_hello, TGZR_HELLO_MT_menu, TGZR_HELLO_PT_panel]


def _draw_top_bar_menu(menu: Any, context: Any) -> None:
    menu.layout.menu("TGZR_HELLO_MT_menu")


def register() -> None:
    """The startup hook: called without arguments, inside Blender, once per process."""
    import bpy  # pyright: ignore[reportMissingImports]  # only inside Blender

    if _classes:  # already registered
        return
    _classes.extend(_build_classes())
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_editor_menus.append(_draw_top_bar_menu)  # after File, Edit, Render, Window, Help
    _menu_draw.append(_draw_top_bar_menu)


def unregister() -> None:
    """Undo :func:`register` (Native Apps never calls it; for tests and reloading by hand)."""
    import bpy  # pyright: ignore[reportMissingImports]  # only inside Blender

    for draw in _menu_draw:
        bpy.types.TOPBAR_MT_editor_menus.remove(draw)
    _menu_draw.clear()
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
    _classes.clear()
