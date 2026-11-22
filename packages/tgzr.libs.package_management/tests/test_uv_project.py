"""UVProject against local wheels (slow: runs uv)."""

from __future__ import annotations

import json
import sys

import pytest
from pm_wheels import make_wheel
from tgzr.libs.package_management.pyproject import Project, PyProject
from tgzr.libs.package_management.uv import UvEvent, UvEventKind, classify, uv_executable
from tgzr.libs.package_management.uv_project import ProjectError, UVProject, _report_from_events, _report_from_json

pytestmark = pytest.mark.slow

PY = f"{sys.version_info.major}.{sys.version_info.minor}"


@pytest.fixture
def wheels(tmp_path):
    uv_executable()  # skips nothing: uv is a dependency of this package
    folder = tmp_path / "wheels"
    folder.mkdir()
    make_wheel(folder, "acme-plugin", "1.0.0", ("acme-base>=1",))
    make_wheel(folder, "acme-plugin", "2.0.0", ("acme-base>=1",))
    make_wheel(folder, "acme-base", "1.2.0")
    return folder


def _pyproject(wheels, *deps: str) -> PyProject:
    pp = PyProject(project=Project(name="client", version="0", requires_python=f"=={PY}.*", dependencies=list(deps)))
    pp.uv.package = False
    pp.uv.no_index = True
    pp.uv.find_links = [str(wheels)]
    return pp


def test_create_sync_and_state(tmp_path, wheels):
    events: list[UvEvent] = []
    project = UVProject.create(
        tmp_path / "p", _pyproject(wheels, "acme-plugin==1.0.0"), python=sys.executable, on_event=events.append
    )
    assert project.python.exists() and project.python_version().startswith(PY)
    report = project.sync()
    assert report.installed == {"acme-base": "1.2.0", "acme-plugin": "1.0.0"}
    assert report.lock_action == "create"
    assert project.locked() == {"acme-base": "1.2.0", "acme-plugin": "1.0.0"}
    assert project.installed() == {"acme-base": "1.2.0", "acme-plugin": "1.0.0"}
    kinds = {e.kind for e in events}
    assert UvEventKind.CHANGE in kinds and UvEventKind.PROGRESS in kinds
    assert not any(e.kind is UvEventKind.OUTPUT for e in events)  # the JSON report is not streamed
    assert any(e.line == " + acme-plugin==1.0.0" for e in events)


def test_hand_edit_then_sync(tmp_path, wheels):
    project = UVProject.create(tmp_path / "p", _pyproject(wheels, "acme-plugin==1.0.0"), python=sys.executable)
    project.sync()
    text = project.pyproject_path.read_text().replace('"acme-plugin==1.0.0",', '"acme-plugin==2.0.0",  # by hand')
    project.pyproject_path.write_text(text)
    report = project.sync()
    assert report.installed == {"acme-plugin": "2.0.0"}
    assert report.uninstalled == {"acme-plugin": "1.0.0"}
    pp = project.load()
    pp.project.dependencies.append("acme-base>=1")
    project.save(pp)
    assert '"acme-plugin==2.0.0",  # by hand' in project.pyproject_path.read_text()
    assert project.sync().changes == []


def test_add_remove_run(tmp_path, wheels):
    project = UVProject.create(tmp_path / "p", _pyproject(wheels), python=sys.executable)
    project.add(["acme-plugin<2"])
    assert project.load().project.dependencies == ["acme-plugin<2"]
    assert project.installed()["acme-plugin"] == "1.0.0"
    out: list[UvEvent] = []
    project.on_event = out.append
    res = project.run(["python", "-c", "import acme_plugin, sys; print(sys.prefix)"])
    assert res.stdout.strip() == str(project.venv_path)
    assert UvEvent(UvEventKind.OUTPUT, str(project.venv_path), "stdout") in out
    project.remove(["acme-plugin"])
    assert project.installed() == {}


def test_failures(tmp_path, wheels):
    project = UVProject.create(tmp_path / "p", _pyproject(wheels, "acme-plugin==9"), python=sys.executable)
    with pytest.raises(ProjectError, match="(?s)uv sync failed: .*acme-plugin") as e:
        project.sync()
    assert e.value.result is not None and e.value.result.returncode != 0
    with pytest.raises(ProjectError, match="already exists"):
        UVProject.create(project.path, _pyproject(wheels))
    snap = project.snapshot()
    with pytest.raises(ProjectError, match="uv add failed"):
        project.add(["acme-base==7"])
    assert project.load().project.dependencies == ["acme-plugin==9"]  # uv add changes nothing on failure
    snap.restore(sync=False)
    with pytest.raises(ProjectError, match="exited|failed"):
        project.run(["python", "-c", "raise SystemExit(3)"])
    assert project.run(["python", "-c", "raise SystemExit(3)"], check=False).returncode == 3
    with pytest.raises(ProjectError, match="not a uv project"):
        UVProject(tmp_path / "nothing").load()


def test_text_report_when_json_changes():
    assert _report_from_json("not json") is None
    assert _report_from_json(json.dumps({"sync": {"changes": [{"nom": "x"}]}})) is None
    events = [
        UvEvent(UvEventKind.PROGRESS, "Resolved 3 packages in 2ms", "stderr"),
        UvEvent(UvEventKind.CHANGE, " - acme-plugin==1.0.0", "stderr"),
        UvEvent(UvEventKind.CHANGE, " + acme-plugin==2.0.0", "stderr"),
    ]
    report = _report_from_events(events)
    assert not report.from_json
    assert report.installed == {"acme-plugin": "2.0.0"} and report.uninstalled == {"acme-plugin": "1.0.0"}


def test_json_report_shape():
    """The preview schema as seen on uv 0.9.29 and 0.13.7."""
    stdout = json.dumps(
        {
            "schema": {"version": "preview"},
            "sync": {
                "environment": {"python": {"path": "/p/.venv/bin/python3"}},
                "action": "check",
                "changes": [
                    {"name": "acme-plugin", "version": "1.0.0", "action": "uninstalled"},
                    {"name": "acme-plugin", "version": "2.0.0", "action": "installed"},
                ],
            },
            "lock": {"path": "/p/uv.lock", "action": "update"},
        }
    )
    report = _report_from_json(stdout)
    assert report is not None and report.from_json
    assert report.lock_action == "update" and report.python == "/p/.venv/bin/python3"
    assert report.installed == {"acme-plugin": "2.0.0"} and report.uninstalled == {"acme-plugin": "1.0.0"}


def test_classify():
    assert classify(" + a==1") is UvEventKind.CHANGE
    assert classify(" - a==1") is UvEventKind.CHANGE
    assert classify("Resolved 3 packages in 2ms") is UvEventKind.PROGRESS
    assert classify("warning: Failed to hardlink files") is UvEventKind.WARNING
    assert classify("         If the cache ...", UvEventKind.WARNING) is UvEventKind.WARNING
    assert classify("error: No solution found") is UvEventKind.ERROR
    assert classify("  × No solution found when resolving dependencies:") is UvEventKind.ERROR
    assert classify("  ╰─▶ Because ...", UvEventKind.ERROR) is UvEventKind.ERROR
    assert classify("Installed 2 packages", UvEventKind.ERROR) is UvEventKind.PROGRESS
