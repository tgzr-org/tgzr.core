"""The Blender example (V3-D61): its startup hook is declared, it imports without Blender, and
(with ``TGZR_TEST_BLENDER``) a real Blender started by Native Apps gets the Hello TGZR menu,
panel and command."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from importlib.metadata import entry_points
from pathlib import Path

import pytest
from na_fakes import FakeRunner, FakeSession
from tgzr.edge.native_apps.blender import STARTUP_GROUP, Blender
from tgzr.libs.native_apps import NativeApps

PACKAGE = Path(__file__).resolve().parents[1]


def test_the_startup_hook_is_declared_and_imports_without_blender():
    [hook] = [ep for ep in entry_points(group=STARTUP_GROUP) if ep.name == "hello_tgzr"]
    assert hook.value == "tgzr.edge.native_apps.blender_example:register"
    assert callable(hook.load())
    assert "bpy" not in sys.modules


@pytest.mark.blender
@pytest.mark.slow
def test_a_real_blender_gets_the_menu_the_panel_and_the_command(tmp_path):
    exe = os.environ.get("TGZR_TEST_BLENDER")
    if not exe:
        pytest.skip("TGZR_TEST_BLENDER is not set (a Blender 5.3 executable)")
    wheels = tmp_path / "wheels"
    subprocess.run(["uv", "build", "--wheel", "--out-dir", str(wheels), str(PACKAGE)], check=True, capture_output=True)
    ops = [{"op": "add", "requirement": "tgzr.edge.native_apps.blender_example"}]
    apps = NativeApps(
        "https://org.test",
        tmp_path / "na",
        session=FakeSession({"SH010": [("PX", "PX", {"apps": {"blender": {"requirements": ops}}})]}),
        runner=FakeRunner(),
        plugins=[Blender()],
        indexes=[],
        find_links=[str(wheels)],
    )
    apps.config.set_executable("blender", "5.3", exe)
    plan = apps.plan("blender", "SH010", background=True)
    out = tmp_path / "hello.json"
    check = (
        "import bpy, json, os\n"
        "menus = [f.__name__ for f in bpy.types.TOPBAR_MT_editor_menus._dyn_ui_initialize()]\n"
        "result = bpy.ops.tgzr_hello.hello()\n"
        "obj = bpy.context.view_layer.objects.active\n"
        "json.dump({'menus': menus, 'result': sorted(result), 'type': obj.type, 'body': obj.data.body,\n"
        "           'panel': bpy.types.TGZR_HELLO_PT_panel.bl_category, 'menu': bpy.types.TGZR_HELLO_MT_menu.bl_label},\n"
        "          open(os.environ['HELLO_OUT'], 'w'))\n"
    )
    argv = [*plan.spec.argv, "--python-expr", check]  # after the startup script, as an artist would
    env = plan.env.apply({**os.environ, "HELLO_OUT": str(out), "TGZR_CONTEXT": "SH010"})
    proc = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "startup hooks: hello_tgzr" in proc.stdout
    seen = json.loads(out.read_text())
    assert "_draw_top_bar_menu" in seen["menus"] and seen["menu"] == "Hello TGZR"
    assert seen["panel"] == "Hello TGZR"
    assert seen["result"] == ["FINISHED"] and seen["type"] == "FONT" and seen["body"] == "world"
