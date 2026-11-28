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

import bpy  # pyright: ignore[reportMissingImports]

out: dict[str, object] = {"python": ".".join(map(str, sys.version_info[:3])), "blender": bpy.app.version_string}


def _ops_registered(name: str) -> bool:
    return hasattr(bpy.types, name)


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

    # a test plugin and a refused one, from a folder the test prepared
    sys.path.append(os.environ["TGZR_TEST_PLUGINS"])
    rt.unload_plugins()
    out["example_ops_after_unload"] = _ops_registered("TGZR_OT_example_tasks")
    rt.load_plugins()
    out["plugins"] = [p.to_json() for p in rt.plugins]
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
