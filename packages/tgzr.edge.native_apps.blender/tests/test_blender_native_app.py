"""Blender for Native Apps (V3-D61): versions, installs found in the standard places, the
command, and (with ``TGZR_TEST_BLENDER``) a real background Blender running a startup hook."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from na_fakes import FakeRunner, FakeSession
from na_wheels import make_project
from tgzr.edge.native_apps import blender as plugin
from tgzr.edge.native_apps.blender import STARTUP, Blender, install_version
from tgzr.libs.native_apps import LaunchRequest, NativeApps, load_plugins


def _fake_install(root: Path, version: str) -> Path:
    exe = root / "blender"
    (root / version / "python" / "lib").mkdir(parents=True)
    exe.write_text("")
    return exe


def test_the_plugin_is_declared():
    apps, broken = load_plugins()
    assert broken == [] and "blender" in [a.name for a in apps]
    b = Blender()
    assert b.default_version() == "5.3" and b.python_version("4.2") == "3.11" and b.extensions == (".blend",)


def test_installs_are_found_with_their_version(tmp_path, monkeypatch):
    a = _fake_install(tmp_path / "blender-4.5.3-linux-x64", "4.5")
    b = _fake_install(tmp_path / "blender-5.3.0-linux-x64", "5.3")
    monkeypatch.setattr(plugin, "_patterns", lambda: [str(tmp_path / "blender-*" / "blender")])
    found = Blender().find_installs()
    assert [(i.version, i.executable) for i in found] == [("4.5", a), ("5.3", b)]
    assert install_version(tmp_path / "nowhere" / "blender") is None


def test_a_folder_is_accepted_for_its_executable(tmp_path):
    exe = _fake_install(tmp_path / "portable", "5.3")
    assert Blender().executable_of(tmp_path / "portable") == exe
    assert Blender().executable_of(exe) == exe


def test_the_command_opens_one_file_with_the_startup_script(tmp_path):
    site = tmp_path / "site"
    exe = tmp_path / "blender"
    gui = Blender().launch(LaunchRequest("5.3", exe, ("/p/a.blend", "/p/b.blend"), site=site))
    assert STARTUP.is_file() and STARTUP.parent == Path(plugin.__file__).parent  # the installed plugin's file
    assert gui.argv == [str(exe), "/p/a.blend", "--python", str(STARTUP)]
    bg = Blender().launch(LaunchRequest("5.3", exe, ("/p/a.blend",), background=True, site=site))
    assert bg.argv == [str(exe), "-b", "/p/a.blend", "--python-exit-code", "1", "--python", str(STARTUP)]
    assert gui.env.apply() == bg.env.apply() == {"TGZR_SERVICES": "1"}  # its packages' services load
    # no environment: Blender as is
    as_is = Blender().launch(LaunchRequest("5.3", exe, ()))
    assert as_is.argv == [str(exe)] and as_is.env.apply() == {}
    assert Blender().runtime_requirements("5.3") == []


@pytest.mark.parametrize("value", ["0", None])
def test_the_settings_may_turn_the_services_off(tmp_path, monkeypatch, value):
    requirement = {"op": "add", "requirement": "studio-hook"}
    op = {"op": "set", "name": "TGZR_SERVICES", "value": value} if value else {"op": "delete", "name": "TGZR_SERVICES"}
    levels = {
        "SH010": [("PX", "PX", {"apps": {"blender": {"requirements": [requirement]}}})],
        "SH020": [("PX", "PX", {"apps": {"blender": {"requirements": [requirement], "env": [op]}}})],
    }
    apps = NativeApps(
        "https://org.test", tmp_path, session=FakeSession(levels), runner=FakeRunner(), plugins=[Blender()]
    )
    apps.config.set_executable("blender", "5.3", str(_fake_install(tmp_path / "blender", "5.3")))
    monkeypatch.setattr(apps, "_environment", lambda *a: SimpleNamespace(key="k"))  # nothing installed
    assert apps.plan("blender", "SH010").env.apply()["TGZR_SERVICES"] == "1"
    assert apps.plan("blender", "SH020").env.apply().get("TGZR_SERVICES") == value


def test_importing_the_startup_script_runs_nothing(capsys):
    path = list(sys.path)
    from tgzr.edge.native_apps.blender import startup

    assert sys.path == path and capsys.readouterr().out == "" and startup.GROUP == plugin.STARTUP_GROUP


def test_the_entry_s_exit_code(tmp_path, monkeypatch, capsys):
    from tgzr.edge.native_apps.blender import startup

    (tmp_path / "studio_batch.py").write_text(
        "import sys\n"
        "def none(): pass\n"
        "def three(): return 3\n"
        "def false(): return False\n"
        "def text(): return 'done'\n"
        "def exits(): sys.exit(4)\n"
        "def exits_text(): sys.exit('bad input')\n"
        "def fails(): raise RuntimeError('broken scene')\n"
        "class Tools:\n"
        "    @staticmethod\n"
        "    def build(): return 5\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    codes = {
        name: startup.call_entry(f"studio_batch:{name}")
        for name in ("none", "three", "false", "text", "exits", "exits_text", "fails", "Tools.build")
    }
    assert codes == {
        "none": 0,
        "three": 3,
        "false": 1,
        "text": 1,
        "exits": 4,
        "exits_text": 1,
        "fails": 1,
        "Tools.build": 5,
    }
    assert startup.call_entry("studio_batch:missing") == 1
    out, err = capsys.readouterr()
    assert "TGZR: running the entry studio_batch:three" in out
    assert "TGZR: the entry studio_batch:three ended with exit code 3" in out
    assert "RuntimeError: broken scene" in err and "bad input" in err


def _editable_site(tmp_path: Path) -> tuple[Path, Path]:
    """A site folder as an editable install leaves it: a .pth to a source folder, and the
    distribution's metadata declaring a startup hook (writes STUDIO_HOOK_OUT)."""
    site, src = tmp_path / "site", tmp_path / "src"
    (src / "studio_dev").mkdir(parents=True)
    (src / "studio_dev" / "__init__.py").write_text(
        "import os, pathlib\ndef register():\n    pathlib.Path(os.environ['STUDIO_HOOK_OUT']).write_text('ran')\n"
    )
    info = site / "studio_dev-0.1.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: studio-dev\nVersion: 0.1\n")
    (info / "entry_points.txt").write_text(f"[{plugin.STARTUP_GROUP}]\nstudio_dev = studio_dev:register\n")
    (site / "_editable_impl_studio_dev.pth").write_text(f"{src}\n")
    return site, src


def _run_startup(python: list[str], tmp_path: Path) -> subprocess.CompletedProcess[str]:
    site, src = _editable_site(tmp_path)
    env = {
        **os.environ,
        "TGZR_NATIVE_APP_SITE": str(site),
        "TGZR_NATIVE_APP": "blender",
        "TGZR_CONTEXT": "SH010",
        "TGZR_NATIVE_APP_EDITABLE": f"studio-dev={src.parent}",
        "STUDIO_HOOK_OUT": str(tmp_path / "out.txt"),
    }
    return subprocess.run([*python, "-I", str(STARTUP)], env=env, capture_output=True, text=True, timeout=300)


def _check_startup(proc: subprocess.CompletedProcess[str], tmp_path: Path) -> None:
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert f"TGZR: editable packages (this computer only): studio-dev={tmp_path}" in proc.stdout
    assert "TGZR: blender started in SH010; startup hooks: studio_dev" in proc.stdout
    assert (tmp_path / "out.txt").read_text() == "ran"


def test_the_startup_script_loads_editable_packages_and_runs_the_hooks(tmp_path):
    _check_startup(_run_startup([sys.executable], tmp_path), tmp_path)


@pytest.mark.slow
def test_the_startup_script_runs_on_python_3_10(tmp_path):
    """The oldest Python an app may bundle (V3-D61): ruff checks the syntax, this the APIs."""
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is not on PATH")
    _check_startup(_run_startup([uv, "run", "--no-project", "--python", "3.10", "python"], tmp_path), tmp_path)


def _hook_wheel(folder: Path) -> None:
    """studio-hook 1.0: a startup hook writing a file named by STUDIO_HOOK_OUT."""
    dist, info = "studio_hook", "studio_hook-1.0.dist-info"
    files = {
        f"{dist}/__init__.py": (
            "import os, pathlib\n"
            "def register():\n"
            "    import bpy\n"
            "    pathlib.Path(os.environ['STUDIO_HOOK_OUT']).write_text(bpy.app.version_string + '|' + os.environ['TGZR_CONTEXT'])\n"
            "def build():\n"
            "    import bpy, json\n"
            "    hooked = pathlib.Path(os.environ['STUDIO_HOOK_OUT']).exists()\n"
            "    result = {'file': bpy.data.filepath, 'hooked': hooked}\n"
            "    pathlib.Path(os.environ['TGZR_RUN_RESULT']).write_text(json.dumps(result))\n"
            "    return 3\n"
        ),
        f"{info}/METADATA": "Metadata-Version: 2.1\nName: studio-hook\nVersion: 1.0\n",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: tests\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        f"{info}/entry_points.txt": "[tgzr.native_apps.blender.startup]\nstudio = studio_hook:register\n",
    }

    def h(data: str) -> str:
        return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data.encode()).digest()).rstrip(b"=").decode()

    record = "".join(f"{n},{h(d)},{len(d.encode())}\n" for n, d in files.items()) + f"{info}/RECORD,,\n"
    with zipfile.ZipFile(folder / "studio_hook-1.0-py3-none-any.whl", "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
        z.writestr(f"{info}/RECORD", record)


@pytest.mark.blender
@pytest.mark.slow
def test_a_real_blender_runs_the_environment_s_startup_hooks(tmp_path):
    exe = os.environ.get("TGZR_TEST_BLENDER")
    if not exe:
        pytest.skip("TGZR_TEST_BLENDER is not set (a Blender 5.3 executable)")
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    _hook_wheel(wheels)
    dev = make_project(
        tmp_path / "dev" / "studio-dev",
        "studio-dev",
        code="import os, pathlib\ndef register():\n    pathlib.Path(os.environ['STUDIO_HOOK_OUT'] + '.dev').write_text('dev')\n",
        entry_points=f"[{plugin.STARTUP_GROUP}]\nstudio_dev = studio_dev:register\n",
    )
    levels = {
        "SH010": [("PX", "PX", {"apps": {"blender": {"requirements": [{"op": "add", "requirement": "studio-hook"}]}}})]
    }
    apps = NativeApps(
        "https://org.test",
        tmp_path / "na",
        session=FakeSession(levels),
        runner=FakeRunner(),
        plugins=[Blender()],
        indexes=[],
        find_links=[str(wheels)],
    )
    apps.config.set_executable("blender", "5.3", exe)
    apps.config.add_editable("blender", str(dev))
    plan = apps.plan("blender", "SH010", background=True)
    out = tmp_path / "hook.txt"
    env = plan.env.apply({**os.environ, "STUDIO_HOOK_OUT": str(out), "TGZR_CONTEXT": "SH010"})
    proc = subprocess.run(plan.spec.argv, env=env, capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert f"TGZR: editable packages (this computer only): studio-dev={dev}" in proc.stdout
    assert "TGZR: blender started in SH010; startup hooks: studio, studio_dev" in proc.stdout
    version, entity = out.read_text().split("|")
    assert version.startswith("5.3") and entity == "SH010"
    assert Path(f"{out}.dev").read_text() == "dev"  # the editable package's hook


@pytest.mark.blender
@pytest.mark.slow
def test_a_real_blender_runs_an_entry_in_the_background(tmp_path):
    """The entry runs after the hooks, on the opened file; Blender exits with its code."""
    exe = os.environ.get("TGZR_TEST_BLENDER")
    if not exe:
        pytest.skip("TGZR_TEST_BLENDER is not set (a Blender 5.3 executable)")
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    _hook_wheel(wheels)
    levels = {
        "SH010": [("PX", "PX", {"apps": {"blender": {"requirements": [{"op": "add", "requirement": "studio-hook"}]}}})]
    }
    apps = NativeApps(
        "https://org.test",
        tmp_path / "na",
        session=FakeSession(levels),
        runner=FakeRunner(),
        plugins=[Blender()],
        indexes=[],
        find_links=[str(wheels)],
    )
    apps.config.set_executable("blender", "5.3", exe)
    scene = tmp_path / "sh010.blend"
    saved = subprocess.run(
        [
            exe,
            "-b",
            "--factory-startup",
            "--python-expr",
            f"import bpy; bpy.ops.wm.save_as_mainfile(filepath={str(scene)!r})",
        ],
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert scene.is_file(), saved.stdout + saved.stderr
    plan = apps.plan("blender", "SH010", [str(scene)], background=True, entry="studio_hook:build")
    result = tmp_path / "result.json"
    env = plan.env.apply(
        {
            **os.environ,
            "STUDIO_HOOK_OUT": str(tmp_path / "hook.txt"),
            "TGZR_CONTEXT": "SH010",
            "TGZR_RUN_RESULT": str(result),
        }
    )
    proc = subprocess.run(plan.spec.argv, env=env, capture_output=True, text=True, timeout=300)
    assert proc.returncode == 3, proc.stdout + proc.stderr
    assert "TGZR: the entry studio_hook:build ended with exit code 3" in proc.stdout
    assert json.loads(result.read_text()) == {"file": str(scene), "hooked": True}
