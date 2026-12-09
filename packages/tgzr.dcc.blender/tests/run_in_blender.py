"""Runs inside Blender, after the bootstrap (``blender -b --factory-startup
--python-exit-code 1 --python <bootstrap> --python run_in_blender.py``).

``TGZR_TEST_STEP``:
* ``save``: save the open scene to ``TGZR_TEST_FILE`` (the context is stamped on save);
* ``main``: plugins (example, a test plugin and a refused one, register and
  unregister), save, open another context's file (relaunch decision, relaunch
  through the agent), open a file of the same environment.

Writes what it saw as JSON to ``TGZR_TEST_OUT``. Standard library and bpy only.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

import bpy  # pyright: ignore[reportMissingImports]

out: dict[str, object] = {"python": ".".join(map(str, sys.version_info[:3])), "blender": bpy.app.version_string}


def _ops_registered(name: str) -> bool:
    return hasattr(bpy.types, name)


def default_services(rt) -> dict[str, object]:
    from typing import Literal

    from pydantic import BaseModel, Field
    from tgzr.dcc.blender.services import ask_operator
    from tgzr.dcc.core.services import DccUI, InputRequired, WorkFiles

    class ShotForm(BaseModel):
        frames: int = Field(ge=1, le=100, title="Frames")
        quality: Literal["draft", "final"] = "draft"

    seen: dict[str, object] = {}
    files, ui = rt.ctx.service(WorkFiles), rt.ctx.service(DccUI)
    seen["classes"] = [type(files).__name__, type(ui).__name__]
    ui.notify("hello from the test", "warning")
    with ui.progress("Building", 3) as progress:
        progress.update(1, "one")
    answers: list[object] = []
    ui.ask(ShotForm, title="Shot", values={"frames": 10}, on_done=answers.append)
    try:
        ui.ask(ShotForm, title="Shot", on_done=answers.append)
    except InputRequired as e:
        seen["missing"] = e.missing
    # the GUI's dialog operator, executed without its dialog
    _cls, idname = ask_operator(ShotForm, title="Shot", values=None, on_done=answers.append)
    group, name = idname.split(".")
    getattr(getattr(bpy.ops, group), name)("EXEC_DEFAULT", frames=12, quality="final")
    seen["answers"] = [a.model_dump() if a is not None else None for a in answers]
    # work files
    own, other = os.environ["TGZR_TEST_FILE"], os.environ["TGZR_TEST_OTHER_FILE"]
    files.new()
    seen["new_current"] = str(files.current())
    bpy.ops.object.empty_add()  # through an operator: Blender marks the file modified
    seen["modified"] = files.is_modified()
    seen["saved"] = str(files.save(Path(own)))
    seen["stamp"] = bpy.context.scene.get("tgzr_context")
    seen["modified_after_save"] = files.is_modified()
    decision = files.open(Path(other))
    seen["open_other"] = [decision.kind, str(files.current())]  # background: not kept open
    seen["open_own"] = [files.open(Path(own)).kind, str(files.current())]
    return seen


def scene_naming() -> dict[str, object]:
    """Entities as collections (V3-D64), named by the default scheme over a fake tree."""
    from tgzr.dcc.blender.naming import NameTaken, collection_for, entity_of
    from tgzr.libs.naming import DefaultScheme, SceneSpec
    from tgzr.libs.naming.testing import FakeTree

    tree = FakeTree()
    px = tree.add("project", "PX")
    bob = tree.add("asset", "bob", tree.add("group", "chars", px))
    naming = tree.naming({"default": DefaultScheme})
    seen: dict[str, object] = {}
    coll = collection_for(naming, bob.id, SceneSpec(instance="2"))
    seen["names"] = [coll.name, [c.name for c in bpy.context.scene.collection.children]]
    seen["again"] = collection_for(naming, bob.id, SceneSpec(instance="2")) == coll
    found, spec = entity_of(naming, px.id, coll)
    seen["back"] = [found.id == bob.id, spec.instance]
    bpy.data.collections.new("bob")  # elsewhere in the file: not under chars
    try:
        collection_for(naming, bob.id)
    except NameTaken as e:
        seen["taken"] = str(e)
    return seen


def main() -> None:
    from tgzr.dcc.core import runtime

    rt = runtime.current()
    assert rt is not None, "the bootstrap did not start the runtime"
    out["sys_path0"] = sys.path[0]
    out["lock_hash"] = rt.ctx.lock_hash
    out["entity"] = rt.ctx.entity.id
    out["menu_registered"] = _ops_registered("TOPBAR_MT_tgzr")
    out["warnings"] = list(rt.ctx.warnings)
    out["start_decision"] = rt.last_decision.to_json() if rt.last_decision else None
    step = os.environ["TGZR_TEST_STEP"]
    if step == "save":
        bpy.ops.wm.save_as_mainfile(filepath=os.environ["TGZR_TEST_FILE"])
        out["stamp"] = bpy.context.scene.get("tgzr_context")
        return

    import numpy  # provided by Blender, never installed by tgzr

    out["numpy"] = [numpy.__version__, os.path.dirname(numpy.__file__)]
    out["plugins_at_start"] = [p.to_json() for p in rt.plugins]
    out["menu_at_start"] = [[m.label, m.operator] for m in rt.ctx.menu_items]
    out["example_ops"] = _ops_registered("TGZR_OT_example_tasks")

    # the default DCC services (V3-D53), before the test plugins replace WorkFiles
    out["services"] = default_services(rt)
    out["naming"] = scene_naming()

    # a test plugin and a refused one, from a folder the test prepared
    sys.path.append(os.environ["TGZR_TEST_PLUGINS"])
    rt.unload_plugins()
    out["example_ops_after_unload"] = _ops_registered("TGZR_OT_example_tasks")
    rt.load_plugins()
    out["plugins"] = [p.to_json() for p in rt.plugins]
    from tgzr.dcc.core.services import WorkFiles

    out["workfiles_after_prod"] = type(rt.ctx.service(WorkFiles)).__name__
    svc_user = next((p.plugin for p in rt.plugins if p.name == "svc_user" and p.plugin), None)
    out["service_hello"] = getattr(svc_user, "said", None)
    out["hello_registered"] = _ops_registered("TGZR_OT_test_hello")
    out["menu"] = [[m.label, m.operator] for m in rt.ctx.menu_items]
    rt.unload_plugins()
    out["hello_after_unload"] = _ops_registered("TGZR_OT_test_hello")
    out["menu_after_unload"] = [[m.label, m.operator] for m in rt.ctx.menu_items]

    # context written on save
    own = os.environ["TGZR_TEST_FILE"]
    bpy.ops.wm.save_as_mainfile(filepath=own)
    out["stamp"] = bpy.context.scene.get("tgzr_context")

    # another context's file: relaunch offered, the decision returned in background mode
    bpy.ops.wm.open_mainfile(filepath=os.environ["TGZR_TEST_OTHER_FILE"])
    out["other_decision"] = rt.last_decision.to_json() if rt.last_decision else None
    out["relaunch"] = sorted(bpy.ops.tgzr.relaunch_prompt("EXEC_DEFAULT"))

    # a file of this environment: nothing happens
    bpy.ops.wm.open_mainfile(filepath=own)
    out["own_decision"] = rt.last_decision.to_json() if rt.last_decision else None
    out["handlers_survive_loads"] = _ops_registered("TOPBAR_MT_tgzr")


try:
    main()
except BaseException:
    out["error"] = traceback.format_exc()
    raise
finally:
    with open(os.environ["TGZR_TEST_OUT"], "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
