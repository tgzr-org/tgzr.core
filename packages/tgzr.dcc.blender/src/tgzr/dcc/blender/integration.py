"""The built-in TGZR add-on, registered by the bootstrap inside Blender.

* Top-bar **TGZR** menu: the current context (org, entity path, lock hash),
  *Open in TGZR* (``tgzr://`` deep link), *Switch context...*, the plugins'
  entries, loaded and refused plugins, warnings.
* ``save_pre``: writes the scene custom property ``tgzr_context`` (org, entity
  id, lock hash) on every scene.
* ``load_post`` (and the file Blender was started with): a file from another
  lock hash offers **Relaunch in <entity>**; *Open anyway* is allowed and shown
  as a warning in the menu. In background mode (``-b``) nothing is shown: the
  decision is kept in ``runtime.last_decision`` and printed as one
  ``TGZR_OPEN_DECISION:`` JSON line.
"""

from __future__ import annotations

import json
import webbrowser
from typing import Any

import bpy  # pyright: ignore[reportMissingImports]
from bpy.app.handlers import persistent  # pyright: ignore[reportMissingImports]
from tgzr.dcc.core.runtime import CONTEXT_PROPERTY, ContextStamp, DccRuntime, OpenDecision

__all__ = ["check_open_file", "file_stamp", "install", "refresh", "uninstall", "write_stamp"]

DECISION_MARKER = "TGZR_OPEN_DECISION:"

_RT: DccRuntime | None = None
_CLASSES: list[type[Any]] = []


def _rt() -> DccRuntime:
    if _RT is None:
        raise RuntimeError("the TGZR add-on is not installed")
    return _RT


# -- the context in work files ---------------------------------------------------------


def write_stamp() -> ContextStamp:
    stamp = _rt().ctx.stamp()
    for scene in bpy.data.scenes:
        scene[CONTEXT_PROPERTY] = stamp.to_json()
    return stamp


def file_stamp() -> ContextStamp | None:
    for scene in bpy.data.scenes:
        raw = scene.get(CONTEXT_PROPERTY)
        if raw:
            return ContextStamp.from_json(str(raw))
    return None


def check_open_file() -> OpenDecision:
    """Apply the one-context-per-process rule to the open file."""
    rt = _rt()
    decision = rt.ctx.decide_open(file_stamp())
    rt.last_decision = decision
    rt.ctx.warnings[:] = [w for w in rt.ctx.warnings if not w.startswith("Opened anyway")]
    if not decision.offers_relaunch:
        return decision
    if bpy.app.background:
        print(DECISION_MARKER + json.dumps(decision.to_json()), flush=True)
        return decision

    def prompt() -> None:
        try:
            window = bpy.context.window_manager.windows[0]
            with bpy.context.temp_override(window=window):
                bpy.ops.tgzr.relaunch_prompt("INVOKE_DEFAULT")
        except Exception as e:  # noqa: BLE001 - never break file loading
            rt.ctx.warnings.append(f"Opened anyway: {decision.message} ({e})")
        return None

    bpy.app.timers.register(prompt, first_interval=0.1)
    return decision


@persistent
def _on_save_pre(*_args: Any) -> None:
    if _RT is not None:
        write_stamp()


@persistent
def _on_load_post(*_args: Any) -> None:
    if _RT is not None:
        check_open_file()


# -- operators and the menu ------------------------------------------------------------


class TGZR_OT_open_in_tgzr(bpy.types.Operator):
    """Show this context in the TGZR desktop"""

    bl_idname = "tgzr.open_in_tgzr"
    bl_label = "Open in TGZR"

    def execute(self, context: Any) -> set[str]:
        webbrowser.open(_rt().ctx.deep_link())
        return {"FINISHED"}


class TGZR_OT_relaunch_prompt(bpy.types.Operator):
    """This file belongs to another context: relaunch Blender in it"""

    bl_idname = "tgzr.relaunch_prompt"
    bl_label = "Relaunch"
    bl_options = {"INTERNAL"}

    def invoke(self, context: Any, event: Any) -> set[str]:
        decision = _rt().last_decision
        if decision is None or decision.stamp is None:
            return {"CANCELLED"}
        where = decision.stamp.entity_label or decision.stamp.entity_id
        return context.window_manager.invoke_confirm(
            self, event, title="TGZR", message=decision.message, confirm_text=f"Relaunch in {where}"
        )

    def cancel(self, context: Any) -> None:
        decision = _rt().last_decision
        if decision is not None:
            _rt().ctx.warnings.append(f"Opened anyway: {decision.message}")

    def execute(self, context: Any) -> set[str]:
        rt = _rt()
        decision = rt.last_decision
        if decision is None or decision.stamp is None:
            return {"CANCELLED"}
        files = [bpy.data.filepath] if bpy.data.filepath else []
        try:
            rt.ctx.relaunch(decision.stamp, files)
        except Exception as e:  # noqa: BLE001
            self.report({"ERROR"}, f"Relaunch failed: {e}")
            rt.ctx.warnings.append(f"Opened anyway: relaunch failed: {e}")
            return {"CANCELLED"}
        self.report({"INFO"}, "Blender is starting in that context")
        return {"FINISHED"}


class TGZR_OT_switch_context(bpy.types.Operator):
    """Start Blender in another context (an entity id), with the current file"""

    bl_idname = "tgzr.switch_context"
    bl_label = "Switch context..."

    entity_id: bpy.props.StringProperty(name="Entity id")  # type: ignore[valid-type]
    with_file: bpy.props.BoolProperty(name="Open the current file there", default=True)  # type: ignore[valid-type]

    def invoke(self, context: Any, event: Any) -> set[str]:
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context: Any) -> set[str]:
        rt = _rt()
        if not self.entity_id:
            return {"CANCELLED"}
        stamp = ContextStamp(rt.ctx.org, self.entity_id, "")
        files = [bpy.data.filepath] if self.with_file and bpy.data.filepath else []
        try:
            rt.ctx.relaunch(stamp, files)
        except Exception as e:  # noqa: BLE001
            self.report({"ERROR"}, f"Switch failed: {e}")
            return {"CANCELLED"}
        return {"FINISHED"}


class TOPBAR_MT_tgzr(bpy.types.Menu):
    bl_label = "TGZR"
    bl_idname = "TOPBAR_MT_tgzr"

    def draw(self, context: Any) -> None:
        layout = self.layout
        if _RT is None:
            layout.label(text="TGZR is not running")
            return
        ctx = _RT.ctx
        layout.label(text=f"Org: {ctx.org or '-'}", icon="WORLD")
        layout.label(text=f"Context: {ctx.entity.label or '-'}", icon="OUTLINER_COLLECTION")
        layout.label(text=f"Environment: {ctx.lock_hash[:12] or '-'}", icon="PACKAGE")
        layout.separator()
        layout.operator(TGZR_OT_open_in_tgzr.bl_idname)
        layout.operator(TGZR_OT_switch_context.bl_idname)
        if ctx.menu_items:
            layout.separator()
            for item in ctx.menu_items:
                layout.operator(item.operator, text=item.label)
        layout.separator()
        for record in _RT.plugins:
            if record.state == "loaded":
                layout.label(text=f"Plugin {record.name}", icon="CHECKMARK")
            elif record.state == "refused":
                layout.label(text=f"Plugin {record.name} refused: {record.reason}", icon="ERROR")
        for warning in ctx.warnings:
            layout.label(text=warning, icon="ERROR")


def _draw_topbar(self: Any, context: Any) -> None:
    self.layout.menu(TOPBAR_MT_tgzr.bl_idname)


_CLASSES = [TGZR_OT_open_in_tgzr, TGZR_OT_relaunch_prompt, TGZR_OT_switch_context, TOPBAR_MT_tgzr]


def install(rt: DccRuntime) -> None:
    global _RT
    _RT = rt
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_editor_menus.append(_draw_topbar)
    bpy.app.handlers.save_pre.append(_on_save_pre)
    bpy.app.handlers.load_post.append(_on_load_post)
    if bpy.data.filepath:  # started with a file: Blender loaded it before the bootstrap ran
        check_open_file()


def refresh(rt: DccRuntime) -> None:
    if not bpy.app.background:
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type == "TOPBAR":
                    area.tag_redraw()


def uninstall(rt: DccRuntime) -> None:
    global _RT
    for handlers, fn in ((bpy.app.handlers.save_pre, _on_save_pre), (bpy.app.handlers.load_post, _on_load_post)):
        if fn in handlers:
            handlers.remove(fn)
    bpy.types.TOPBAR_MT_editor_menus.remove(_draw_topbar)
    for cls in reversed(_CLASSES):
        if getattr(cls, "is_registered", False):
            bpy.utils.unregister_class(cls)
    _RT = None
