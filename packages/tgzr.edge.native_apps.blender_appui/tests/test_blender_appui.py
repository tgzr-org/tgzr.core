"""AppUI in Blender (V3-D70): the service package is for native apps only, the module imports
without Blender, and (with ``TGZR_TEST_BLENDER``) a real Blender started by Native Apps finds
it, answers ``ask`` in the background and runs an ``ask`` operator."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tgzr.edge.native_apps.blender_appui import SERVICES, BlenderUI
from tgzr.libs.app_ui import AppUI, HeadlessUI

ROOT = Path(__file__).resolve().parents[3]
IN_BLENDER = (
    "tgzr.edge.native_apps.blender_appui",
    "tgzr.libs.app_ui",
    "tgzr.libs.services",
    "tgzr.orgs.connect",
    "tgzr.orgs.contract",
)


def test_the_package_gives_blender_s_ui_inside_native_apps_only():
    assert SERVICES.applies_to("app") and not SERVICES.applies_to("script")
    [p] = SERVICES.provisions()
    assert p.contract is AppUI and p.implementation is BlenderUI
    assert "bpy" not in sys.modules


def test_inside_a_native_app_the_script_context_gives_blender_s_ui(monkeypatch):
    from tgzr.orgs.connect.script import ScriptContext

    monkeypatch.setenv("TGZR_NATIVE_APP", "blender")
    assert isinstance(ScriptContext().service(AppUI), BlenderUI)
    monkeypatch.delenv("TGZR_NATIVE_APP")
    assert isinstance(ScriptContext().service(AppUI), HeadlessUI)  # a plain script


CHECK = """
import json, os, sys
from pydantic import BaseModel, Field
from tgzr.libs.app_ui import AppUI, InputRequired
from tgzr.libs.services import load_service_packages
from tgzr.orgs.connect.script import current
from tgzr.edge.native_apps.blender_appui import BlenderUI, ask_operator
import bpy

class Inputs(BaseModel):
    frames: int = Field(ge=1, le=500)
    comment: str = "none"

found = load_service_packages(runtime="app")
names = sorted(p.name for p in found.packages if any(v.contract is AppUI for v in p.provisions()))
ui = BlenderUI(None)
got = []
ui.ask(Inputs, title="Render", values={"frames": 4}, on_done=got.append)
try:
    ui.ask(Inputs, title="Render", on_done=got.append)
    missing = None
except InputRequired as e:
    missing = e.missing
cls, idname = ask_operator(Inputs, title="Render", values={"comment": "hi"}, on_done=got.append)
group, name = idname.split(".")
result = getattr(getattr(bpy.ops, group), name)("EXEC_DEFAULT", frames=7, comment="from the dialog")
with ui.progress("Building", 2) as p:
    p.update(1, "one")
json.dump({"names": names, "service": type(current.service(AppUI)).__name__, "background": bpy.app.background, "first": got[0].frames, "missing": missing,
           "result": sorted(result), "dialog": got[-1].model_dump()}, open(os.environ["UI_OUT"], "w"))
"""


@pytest.mark.blender
@pytest.mark.slow
def test_a_real_blender_asks_in_the_background_and_runs_the_ask_operator(tmp_path):
    exe = os.environ.get("TGZR_TEST_BLENDER")
    if not exe:
        pytest.skip("TGZR_TEST_BLENDER is not set (a Blender 5.3 executable)")
    from na_fakes import FakeRunner, FakeSession
    from tgzr.edge.native_apps.blender import Blender
    from tgzr.libs.native_apps import NativeApps

    wheels = tmp_path / "wheels"
    for name in IN_BLENDER:
        subprocess.run(
            ["uv", "build", "--wheel", "--quiet", "--out-dir", str(wheels), str(ROOT / "packages" / name)],
            check=True,
            capture_output=True,
        )
    ops = [{"op": "add", "requirement": r} for r in ("tgzr.edge.native_apps.blender_appui", "tgzr.orgs.connect")]
    apps = NativeApps(
        "https://org.test",
        tmp_path / "na",
        session=FakeSession({"SH010": [("PX", "PX", {"apps": {"blender": {"requirements": ops}}})]}),
        runner=FakeRunner(),
        plugins=[Blender()],
        indexes=["https://pypi.org/simple"],  # pydantic
        find_links=[str(wheels)],
    )
    apps.config.set_executable("blender", "5.3", exe)
    plan = apps.plan("blender", "SH010", background=True)
    out = tmp_path / "ui.json"
    env = plan.env.apply({**os.environ, "UI_OUT": str(out)})
    proc = subprocess.run(
        [*plan.spec.argv, "--python-expr", CHECK], env=env, capture_output=True, text=True, timeout=600
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    seen = json.loads(out.read_text())
    assert seen["names"] == ["tgzr.edge.native_apps.blender_appui"] and seen["background"] is True
    assert seen["service"] == "BlenderUI"  # current.service, with nothing to set
    assert seen["first"] == 4 and seen["missing"] == ["frames"]
    assert seen["result"] == ["FINISHED"] and seen["dialog"] == {"frames": 7, "comment": "from the dialog"}
    assert "TGZR_PROGRESS:" in proc.stdout
