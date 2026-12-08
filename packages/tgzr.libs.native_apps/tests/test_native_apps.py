"""Native Apps' runtime (V3-D61): one way to decide the version, the executable, the
environment and the app for a file; explicit errors."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from na_fakes import FakeRunner, FakeSession, Pyapp, Viewer
from na_wheels import make_project, make_wheel
from tgzr.libs.native_apps import (
    EDITABLE_VAR,
    ENTRY_VAR,
    SITE_VAR,
    AmbiguousApp,
    NativeAppError,
    NativeApps,
    NoAppFor,
    NotConfigured,
    NotInstalled,
    UnknownApp,
    UnsupportedVersion,
)

ORG = "https://org.example"


def _apps(tmp_path, levels=None, *, plugins=None, find_links=(), runner=None) -> NativeApps:
    return NativeApps(
        ORG,
        tmp_path / "native_apps",
        session=FakeSession(levels or {}),
        runner=runner if runner is not None else FakeRunner(),
        plugins=plugins if plugins is not None else [Viewer()],
        indexes=[],
        find_links=find_links,
    )


def test_a_basic_app_runs_its_configured_executable_with_the_settings_env(tmp_path):
    exe = tmp_path / "viewer"
    exe.write_text("")
    levels = {
        "SH010": [
            ("org:self", "the organization", {"env": [{"op": "set", "name": "STUDIO", "value": "acme"}]}),
            ("SH010", "SH010", {"apps": {"viewer": {"env": [{"op": "set", "name": "LOOK", "value": "aces"}]}}}),
        ]
    }
    runner = FakeRunner()
    apps = _apps(tmp_path, levels, runner=runner)
    with pytest.raises(
        NotConfigured, match=r"cannot run Viewer: not configured; set its executable in Native Apps > Viewer"
    ):
        apps.run("viewer", "SH010", ["/x/a.png"])
    apps.config.set_executable("viewer", None, str(exe))
    record = apps.run("viewer", "SH010", ["/x/a.png"])
    body = runner.bodies[0]
    assert record["id"] == "run1" and body["argv"] == [str(exe), "/x/a.png"]
    assert body["org"] == ORG and body["entity_id"] == "SH010"
    assert body["label"] == {"app": "Viewer", "native_app": "viewer", "files": "a.png"}
    env = {op["name"]: op["value"] for op in body["env_ops"]}
    assert env == {"TGZR_NATIVE_APP": "viewer", "STUDIO": "acme", "LOOK": "aces"}


def test_the_caller_s_variables_are_set_last_for_this_run_only(tmp_path):
    exe = tmp_path / "viewer"
    exe.write_text("")
    levels = {
        "SH010": [("PX", "PX", {"apps": {"viewer": {"env": [{"op": "set", "name": "STUDIO_REQUEST", "value": "x"}]}}})]
    }
    runner = FakeRunner()
    apps = _apps(tmp_path, levels, runner=runner)
    apps.config.set_executable("viewer", None, str(exe))
    apps.open("/x/a.png", "SH010", env={"STUDIO_REQUEST": '{"task": "layout"}', "EMPTY": ""})
    names = [op["name"] for op in runner.bodies[0]["env_ops"]]
    env = {op["name"]: op["value"] for op in runner.bodies[0]["env_ops"]}
    assert env["STUDIO_REQUEST"] == '{"task": "layout"}' and env["EMPTY"] == ""  # over the settings'
    assert names.index("STUDIO_REQUEST") > names.index("TGZR_NATIVE_APP")
    apps.run("viewer", "SH010")
    assert {op["name"]: op["value"] for op in runner.bodies[1]["env_ops"]}["STUDIO_REQUEST"] == "x"
    with pytest.raises(ValueError, match="env: TGZR_CONTEXT cannot be set by the caller"):
        apps.run("viewer", "SH010", env={"TGZR_CONTEXT": "SH020"})
    with pytest.raises(ValueError, match="env: 'A=B' is not an environment variable name"):
        apps.run("viewer", "SH010", env={"A=B": "1"})
    with pytest.raises(ValueError, match="env: N's value must be a string, not int"):
        apps.run("viewer", "SH010", env={"N": 1})  # type: ignore[dict-item]


def test_a_missing_executable_and_an_unknown_app_say_what_to_do(tmp_path):
    apps = _apps(tmp_path)
    apps.config.set_executable("viewer", None, str(tmp_path / "gone"))
    with pytest.raises(NotInstalled, match="gone does not exist; fix its path in Native Apps > Viewer"):
        apps.run("viewer", "SH010")
    with pytest.raises(UnknownApp, match="no native app 'krita' is installed .installed: viewer.; install its plugin"):
        apps.run("krita", "SH010")
    with pytest.raises(ValueError, match="give the entity"):
        apps.run("viewer", "")


def test_the_version_comes_from_the_settings_and_the_executable_per_version(tmp_path):
    exe1 = tmp_path / "py1"
    exe1.write_text("")
    levels = {
        "SH010": [("PX", "PX", {"apps": {"pyapp": {"version": "1.0"}}})],
        "SH020": [],
        "SH030": [("PX", "PX", {"apps": {"pyapp": {"version": "9"}}})],
    }
    apps = _apps(tmp_path, levels, plugins=[Pyapp()])
    apps.environments.ensure = lambda *a, **k: None  # no environment in this test  # type: ignore[method-assign]
    apps.config.set_executable("pyapp", "1.0", str(exe1))
    plan = apps.plan("pyapp", "SH010")
    assert (plan.version, plan.executable) == ("1.0", exe1)
    # nothing set: the plugin's default (the highest), found on the computer (not configured)
    plan = apps.plan("pyapp", "SH020")
    assert (plan.version, plan.executable) == ("2.0", Path(sys.executable))
    with pytest.raises(UnsupportedVersion, match=r"PyApp 9 is not supported by its plugin \(supported: 1.0, 2.0\)"):
        apps.plan("pyapp", "SH030")


def test_the_app_for_a_file(tmp_path):
    levels = {"SH010": [], "SH020": [("org:self", "the organization", {"extensions": {".py": "viewer"}})]}
    apps = _apps(tmp_path, levels, plugins=[Pyapp(), Viewer()])
    assert apps.app_for("/x/A.PYW", "SH010").name == "pyapp"  # only one: no setting needed
    with pytest.raises(AmbiguousApp, match=r"several native apps open .py files \(PyApp, Viewer\)") as e:
        apps.app_for("/x/a.py", "SH010")
    assert e.value.candidates == ["pyapp", "viewer"]
    assert apps.app_for("/x/a.py", "SH020").name == "viewer"  # the settings choose
    with pytest.raises(NoAppFor, match="no installed native app opens .exr files"):
        apps.app_for("/x/a.exr", "SH010")


def test_an_app_without_python_refuses_packages(tmp_path):
    exe = tmp_path / "viewer"
    exe.write_text("")
    levels = {"SH010": [("PX", "PX", {"apps": {"viewer": {"requirements": [{"op": "add", "requirement": "numpy"}]}}})]}
    apps = _apps(tmp_path, levels)
    apps.config.set_executable("viewer", None, str(exe))
    with pytest.raises(NativeAppError, match=r"Viewer has no Python: its packages \(numpy\) cannot be installed"):
        apps.run("viewer", "SH010")


class EntryApp(Pyapp):
    """PyApp whose startup code runs entries, with no runtime package of its own."""

    runs_entries = True

    def runtime_requirements(self, version):
        return []


def test_an_entry_is_passed_to_the_app_and_recorded(tmp_path, monkeypatch):
    ops = [{"op": "add", "requirement": "acme-batch"}]
    levels = {"SH010": [("PX", "PX", {"apps": {"pyapp": {"requirements": ops}}})], "SH020": []}
    runner = FakeRunner()
    apps = _apps(tmp_path, levels, plugins=[EntryApp(), Viewer()], runner=runner)
    with pytest.raises(ValueError, match="entry 'acme.batch': expected 'package.module:function'"):
        apps.run("pyapp", "SH010", entry="acme.batch")
    with pytest.raises(
        NativeAppError, match="cannot run the entry acme.batch:run in Viewer: its plugin does not run entries"
    ):
        apps.run("viewer", "SH010", entry="acme.batch:run")
    with pytest.raises(
        NativeAppError,
        match=r"cannot run the entry acme.batch:run in PyApp 2.0: its environment is empty for this entity; "
        "add the entry's package",
    ):
        apps.run("pyapp", "SH020", entry="acme.batch:run")
    built = []

    def environment(app, version, entity_id, ops, editables=()):
        built.append(ops.apply())
        return SimpleNamespace(key="env1")

    monkeypatch.setattr(apps, "_environment", environment)
    apps.open(tmp_path / "scene.pyw", "SH010", app="pyapp", background=True, entry="acme.batch:Tools.run")
    body = runner.bodies[0]
    assert built == [["acme-batch"]]
    assert body["entry"] == "acme.batch:Tools.run" and body["background"] is True
    env = {op["name"]: op["value"] for op in body["env_ops"]}
    assert env[ENTRY_VAR] == "acme.batch:Tools.run" and env[SITE_VAR] == str(apps.environments.site("env1"))
    apps.run("pyapp", "SH010")  # no entry: none passed
    assert runner.bodies[1]["entry"] is None
    assert ENTRY_VAR not in {op["name"] for op in runner.bodies[1]["env_ops"]}


def test_indexes_come_from_the_publisher_policy(tmp_path):
    session = FakeSession(indexes=["https://pi.example/tgzr/beta", "https://pi.example/studio/beta"])
    apps = NativeApps(ORG, tmp_path, session=session, runner=None, plugins=[])
    assert apps.indexes() == ["https://pi.example/tgzr/beta", "https://pi.example/studio/beta"]
    apps.indexes()
    assert session.queries == ["org.publisher_policy"]  # read once


@pytest.mark.slow
def test_the_environment_is_built_once_shared_and_explained(tmp_path):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    make_wheel(wheels, "pyapp-runtime", "1.0")
    make_wheel(wheels, "acme-tools", "2.0", requires=("acme-core>=1",))
    make_wheel(wheels, "acme-core", "1.5")
    ops = [{"op": "add", "requirement": "acme-tools>=2"}]
    levels = {
        "SH010": [("PX", "PX", {"apps": {"pyapp": {"requirements": ops}}})],
        "SH020": [("PX", "PX", {"apps": {"pyapp": {"requirements": ops}}})],
    }
    runner = FakeRunner()
    apps = _apps(tmp_path, levels, plugins=[Pyapp()], find_links=[str(wheels)], runner=runner)
    apps.run("pyapp", "SH010")
    apps.run("pyapp", "SH020")
    [manifest] = apps.environments.list()
    assert manifest.requirements == ["acme-tools>=2", "pyapp-runtime"]
    assert manifest.resolved == {"acme-core": "1.5", "acme-tools": "2.0", "pyapp-runtime": "1.0"}
    assert [(s.label, s.requirement) for s in manifest.sources] == [
        ("PyApp plugin", "pyapp-runtime"),
        ("PX", "acme-tools>=2"),
    ]
    assert {u.entity_id for u in manifest.users} == {"SH010", "SH020"}
    site = apps.environments.site(manifest.key)
    assert (site / "acme_core" / "__init__.py").is_file()
    env = {op["name"]: op["value"] for op in runner.bodies[0]["env_ops"]}
    assert env[SITE_VAR] == str(site) and env["TGZR_NATIVE_APP_VERSION"] == "2.0"
    # a newer release: the environment keeps its packages until it is updated
    make_wheel(wheels, "acme-core", "1.6")
    apps.run("pyapp", "SH010")
    assert apps.environments.list()[0].resolved["acme-core"] == "1.5"
    assert apps.environments.update(manifest.key).resolved["acme-core"] == "1.6"
    assert {u.entity_id for u in apps.environments.manifest(manifest.key).users} == {"SH010", "SH020"}


@pytest.mark.slow
def test_requirements_that_do_not_resolve_say_why(tmp_path):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    make_wheel(wheels, "pyapp-runtime", "1.0")
    levels = {"SH010": [("PX", "PX", {"apps": {"pyapp": {"requirements": [{"op": "add", "requirement": "nothere"}]}}})]}
    apps = _apps(tmp_path, levels, plugins=[Pyapp()], find_links=[str(wheels)])
    with pytest.raises(NativeAppError, match="the requirements do not resolve for Python"):
        apps.run("pyapp", "SH010")
    assert apps.environments.list() == []


def test_editable_packages_that_cannot_be_installed_say_what_to_do(tmp_path):
    exe = tmp_path / "viewer"
    exe.write_text("")
    apps = _apps(tmp_path, {"SH010": []}, plugins=[Viewer(), Pyapp()])
    apps.config.set_executable("viewer", None, str(exe))
    apps.config.add_editable("pyapp", str(tmp_path / "gone"))
    with pytest.raises(
        NativeAppError,
        match=r"cannot run PyApp 2.0: the editable package folder .*gone does not exist; "
        r"fix or remove it in Native Apps > PyApp, editable packages",
    ):
        apps.plan("pyapp", "SH010")
    not_a_project = tmp_path / "notes"
    not_a_project.mkdir()
    apps.config.add_editable("viewer", str(not_a_project))
    with pytest.raises(NativeAppError, match="notes is not a Python project: it has no pyproject.toml"):
        apps.plan("viewer", "SH010")
    make_project(tmp_path / "tool", "acme-tool")
    apps.config.remove_editable("viewer", str(not_a_project))
    apps.config.add_editable("viewer", str(tmp_path / "tool"))
    assert apps.config.load().app("viewer").editable == [str(tmp_path / "tool")]
    with pytest.raises(NativeAppError, match=r"Viewer has no Python: editable packages \(acme-tool\) cannot be"):
        apps.plan("viewer", "SH010")


def _import_value(site: Path, module: str) -> str:
    """``module.VALUE`` in a Python using ``site`` as a native app's startup does."""
    code = (
        "import site, sys; s = sys.argv[1]; sys.path.insert(0, s); site.addsitedir(s); "
        f"import {module}; print({module}.VALUE)"
    )
    # -B: no .pyc, which an edit of the same size in the same second would leave stale
    return subprocess.run(
        [sys.executable, "-I", "-B", "-c", code, str(site)], capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.mark.slow
def test_an_editable_package_replaces_the_required_one_on_this_computer_only(tmp_path):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    make_wheel(wheels, "pyapp-runtime", "1.0")
    make_wheel(wheels, "acme-tools", "2.0", requires=("acme-core>=1",))
    make_wheel(wheels, "acme-core", "1.5")
    make_wheel(wheels, "acme-extra", "1.0")
    tool = make_project(
        tmp_path / "dev" / "acme-tools", "acme-tools", "2.1.dev0", requires=("acme-extra",), code="VALUE = 'v1'\n"
    )
    levels = {
        "SH010": [("PX", "PX", {"apps": {"pyapp": {"requirements": [{"op": "add", "requirement": "acme-tools>=2"}]}}})]
    }
    runner = FakeRunner()
    apps = _apps(tmp_path, levels, plugins=[Pyapp()], find_links=[str(wheels)], runner=runner)
    apps.run("pyapp", "SH010")
    [shared] = apps.environments.list()
    assert shared.editable == {} and shared.resolved["acme-tools"] == "2.0"

    apps.config.add_editable("pyapp", str(tool))
    plan = apps.plan("pyapp", "SH010")
    env = plan.environment
    assert env is not None and env.key != shared.key  # never shared with the environment without it
    assert env.editable == {"acme-tools": str(tool)}
    assert env.resolved == {"acme-extra": "1.0", "pyapp-runtime": "1.0"}  # its own dependencies; not acme-tools
    assert ("this computer", f"acme-tools @ {tool}") in [(s.label, s.requirement) for s in env.sources]
    assert plan.editable == {"acme-tools": str(tool)}
    body = apps.run("pyapp", "SH010")
    assert body["label"]["editable"] == "acme-tools"
    ops = {op["name"]: op["value"] for op in body["env_ops"]}
    assert ops[EDITABLE_VAR] == f"acme-tools={tool}"
    site = apps.environments.site(env.key)
    assert _import_value(site, "acme_tools") == "v1"
    (tool / "src" / "acme_tools" / "__init__.py").write_text("VALUE = 'v2'\n")  # edited: used at the next start
    assert apps.plan("pyapp", "SH010").environment.key == env.key  # type: ignore[union-attr]
    assert _import_value(site, "acme_tools") == "v2"
    assert apps.environments.update(env.key).editable == {"acme-tools": str(tool)}
    # its dependencies change: another environment
    (tool / "pyproject.toml").write_text((tool / "pyproject.toml").read_text() + "\n# changed\n")
    assert apps.plan("pyapp", "SH010").environment.key != env.key  # type: ignore[union-attr]
