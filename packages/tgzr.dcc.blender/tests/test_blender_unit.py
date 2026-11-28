"""tgzr.dcc.blender without Blender: the descriptor, the integration's entry
points and the example plugin's org calls."""

from __future__ import annotations

import sys
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any

import pytest
import tgzr.dcc.blender as integration
from tgzr.dcc.blender import BlenderContext, BlenderPlugin
from tgzr.dcc.blender.descriptor import BlenderDescriptor
from tgzr.dcc.blender.example import ExamplePlugin, context_tasks, mark_done, submit_render
from tgzr.dcc.core import DccInstall, EntityRef
from tgzr.dcc.core.registry import descriptors

EXE = "blender.exe" if sys.platform == "win32" else "blender"


def _exe(folder: Path) -> Path:
    folder.mkdir(parents=True)
    exe = folder / EXE
    exe.write_text("")
    return exe


def test_installs_come_from_the_standard_folders_and_the_env_var(tmp_path, monkeypatch):
    std = _exe(tmp_path / "Blender Foundation" / "Blender 5.3")
    portable = _exe(tmp_path / "tools" / "blender-5.2.1-windows-x64")
    loose = _exe(tmp_path / "custom")
    monkeypatch.setenv("TGZR_DCC_BLENDER_PATHS", f"{portable.parent}{';' if sys.platform == 'win32' else ':'}{loose}")
    desc = BlenderDescriptor(patterns=[str(tmp_path / "Blender Foundation" / "Blender*" / EXE), str(std)])
    installs = desc.find_installs()
    assert [(i.executable, i.version) for i in installs] == [(portable, "5.2.1"), (loose, None), (std, "5.3")]
    assert all(i.name == "blender" for i in installs)


def test_probe_and_launch_commands(tmp_path):
    desc = BlenderDescriptor(patterns=[])
    exe = _exe(tmp_path / "b")
    install = DccInstall(name="blender", executable=exe)
    assert desc.probe_argv(install, "print(1)") == [str(exe), "-b", "--factory-startup", "--python-expr", "print(1)"]
    boot = tmp_path / "tgzr_bootstrap.py"
    assert desc.launch_argv(install, boot, []) == [str(exe), "--python", str(boot)]
    assert desc.launch_argv(install, boot, [tmp_path / "a.blend", tmp_path / "b.blend"], background=True) == [
        str(exe),
        "-b",
        str(tmp_path / "a.blend"),
        "--python",
        str(boot),
    ]
    assert desc.launch_env(install, tmp_path / "site") == {
        "TGZR_DCC_SITE": str(tmp_path / "site"),
        "TGZR_DCC_NAME": "blender",
    }
    assert "bpy" in desc.version_expr


def test_the_integration_is_declared():
    assert isinstance(descriptors()["blender"], BlenderDescriptor)
    eps = {ep.name: ep.value for ep in entry_points(group="tgzr.dcc.blender.plugins")}
    assert eps["example"] == "tgzr.dcc.blender.example:ExamplePlugin"
    assert integration.CONTEXT_CLASS is BlenderContext and integration.PLUGIN_BASE is BlenderPlugin
    assert issubclass(ExamplePlugin, BlenderPlugin) and ExamplePlugin.default_enabled is False
    assert "bpy" not in sys.modules  # nothing imports bpy outside Blender


class FakeSession:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any, Any, dict[str, Any]]] = []

    def query(self, ref: Any, params: Any) -> list[Any]:
        self.calls.append(("query", ref.name, params, {}))
        return ["row"]

    def command(self, ref: Any, payload: Any, **kw: Any) -> Any:
        self.calls.append(("command", ref.name, payload, kw))
        return None


@pytest.fixture
def ctx() -> BlenderContext:
    c = BlenderContext(dcc="blender", org="http://org.test", entity=EntityRef("sh010"), lock_hash="h")
    c._session = FakeSession()  # pyright: ignore[reportPrivateUsage]
    return c


def test_the_example_reads_the_context_tasks_and_marks_one_done(ctx):
    assert context_tasks(ctx) == ["row"]
    mark_done(ctx, "task-1")
    mark_done(ctx, "task-1")
    q, c1, c2 = ctx.session.calls
    assert q[:3] == ("query", "tasks.board", {"parent_id": "sh010", "include_done": False})
    assert c1[1] == "tasks.Assignment.complete" and c1[3]["aggregate_id"] == "task-1"
    assert c1[3]["idempotency_key"] and c1[3]["idempotency_key"] == c2[3]["idempotency_key"]  # a retry is safe


def test_submit_render_says_when_the_jobs_contract_is_missing(ctx, monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "tgzr.orgs.modules.jobs", None)  # not in this environment
    with pytest.raises(RuntimeError, match="jobs module's contract is not in this environment"):
        submit_render(ctx, "C:/work/sh010.blend")
