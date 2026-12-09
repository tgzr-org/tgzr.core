"""Inside a real Blender, in background mode (dcc.md "Tests").

Run when ``TGZR_TEST_BLENDER`` points at a Blender 5.3 executable::

    TGZR_TEST_BLENDER=C:/tools/blender-5.3.0/blender.exe uv run pytest -m blender packages/tgzr.dcc.blender

``test_two_shots_in_blender`` is the M6 manual check done headlessly: the real
agent (fake org, real uv ``--target`` builds with Blender's Python, wheels of
this repository) starts SH010 and SH020 (different specs) in Blender; each runs
its own environment; opening SH020's file in SH010's Blender offers a relaunch,
which asks the agent for a Blender in SH020 with that file.
"""

from __future__ import annotations

import json
import os
import subprocess
import textwrap
from pathlib import Path

import pytest
from agent_fakes import FakeOrg
from dcc_fakes import FakeAgent
from tgzr.dcc.blender.launcher import BlenderLauncher
from tgzr.dcc.core.catalog import build_catalog
from tgzr.dcc.core.registry import ProbeCache
from tgzr.edge.agent import Agent, TokenBroker, UvBuilder
from tgzr.libs.package_management.resolve import Target, compile_lock
from tgzr.libs.package_management.uv import uv_executable
from tgzr.orgs.connect import MemoryTokenStore, Tokens

pytestmark = pytest.mark.blender

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
IN_BLENDER = [  # the packages imported inside Blender (V3-D34)
    "tgzr.orgs.contract",
    "tgzr.orgs.connect",
    "tgzr.dcc.core",
    "tgzr.dcc.blender",
    "tgzr.orgs.modules.directory",
    "tgzr.orgs.modules.tasks",
    "tgzr.libs.services",
    "tgzr.libs.naming",
    "tgzr.orgs.modules.naming",
    "tgzr.orgs.modules.jobs",
]


@pytest.fixture(scope="module")
def blender() -> Path:
    exe = os.environ.get("TGZR_TEST_BLENDER")
    if not exe:
        pytest.skip("TGZR_TEST_BLENDER is not set (path to a Blender 5.3 executable)")
    path = Path(exe)
    assert path.is_file(), f"TGZR_TEST_BLENDER={exe} is not a file"
    return path


@pytest.fixture(scope="module")
def probe(blender, tmp_path_factory):
    desc = BlenderLauncher(patterns=[])
    os.environ[desc.paths_env_var] = str(blender)
    try:
        [install] = desc.find_installs()
        return install, ProbeCache(tmp_path_factory.mktemp("home")).probe(desc, install)
    finally:
        os.environ.pop(desc.paths_env_var, None)


def test_the_probe_reads_blender_5_3(probe):
    install, result = probe
    assert result.dcc_version.startswith("5.3.")
    assert result.python_minor == "3.13"  # Blender 5.3 runs Python 3.13 (V3-D34)
    assert Path(result.python_executable).is_file()
    assert "numpy" in result.provided  # bundled with Blender
    assert result.python_platform.endswith(("windows-msvc", "linux-gnu", "apple-darwin"))


@pytest.fixture(scope="module")
def wheels(tmp_path_factory, blender) -> Path:
    """Wheels of the packages that run inside Blender, as an org's index would serve them."""
    out = tmp_path_factory.mktemp("wheels")
    for name in IN_BLENDER:
        subprocess.run(
            [uv_executable(), "build", "--wheel", "--quiet", "-o", str(out), str(ROOT / "packages" / name)],
            check=True,
            cwd=ROOT,
        )
    return out


def _plugins_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "test_plugins"
    folder.mkdir()
    (folder / "tgzr_test_blender_plugins.py").write_text(
        textwrap.dedent(
            """
            import bpy
            from tgzr.dcc.blender import BlenderPlugin

            class TGZR_OT_test_hello(bpy.types.Operator):
                bl_idname = "tgzr.test_hello"
                bl_label = "Hello"
                def execute(self, context):
                    return {"FINISHED"}

            class Hello(BlenderPlugin):
                name = "hello"
                def register(self, ctx):
                    ctx.register_class(TGZR_OT_test_hello)
                    ctx.menu("Hello", "tgzr.test_hello")

            class Broken(BlenderPlugin):
                name = "broken"
                def register(self, ctx):
                    raise RuntimeError("broken on purpose")

            from tgzr_test_blender_services import Hello as HelloService

            class SvcUser(BlenderPlugin):
                name = "svc_user"
                requires = (HelloService,)
                def register(self, ctx):
                    self.said = ctx.service(HelloService).hello()

            from tgzr.dcc.blender.services import BlenderWorkFiles
            from tgzr.dcc.core import Provide
            from tgzr.dcc.core.services import WorkFiles

            class StudioFiles(BlenderWorkFiles):
                pass

            class StudioFilesPlugin(BlenderPlugin):
                name = "studio_files"
                provides = (Provide(WorkFiles, StudioFiles),)  # PROD: replaces the integration's DEFAULT
                def register(self, ctx):
                    pass
            """
        )
    )
    (folder / "tgzr_test_blender_services.py").write_text(  # a service package (V3-D48)
        textwrap.dedent(
            """
            from abc import abstractmethod
            from tgzr.libs.services import Provide, Service, ServicePackage

            class Hello(Service):
                @abstractmethod
                def hello(self): ...

            class DemoHello(Hello):
                def hello(self):
                    return "hello from " + self.provider.name + " in " + self.provider.context.entity.label

            package = ServicePackage("demo", provides=(Provide(Hello, DemoHello),))
            """
        )
    )
    dist = folder / "tgzr_test_blender_plugins-1.0.dist-info"
    dist.mkdir()
    (dist / "METADATA").write_text("Metadata-Version: 2.1\nName: tgzr-test-blender-plugins\nVersion: 1.0\n")
    (dist / "entry_points.txt").write_text(
        "[tgzr.dcc.blender.plugins]\n"
        "hello = tgzr_test_blender_plugins:Hello\n"
        "broken = tgzr_test_blender_plugins:Broken\n"
        "svc_user = tgzr_test_blender_plugins:SvcUser\n"
        "studio_files = tgzr_test_blender_plugins:StudioFilesPlugin\n"
        "[tgzr.edge.services]\n"
        "demo = tgzr_test_blender_services:package\n"
    )
    return folder


def _headless(argv: list[str], script: Path) -> list[str]:
    """The agent's GUI command made headless: ``-b --factory-startup`` after the
    executable, ``--python-exit-code 1`` and the test script after the bootstrap."""
    return [argv[0], "-b", "--factory-startup", "--python-exit-code", "1", *argv[1:], "--python", str(script)]


def _wait_run(agent: Agent, run_id: str, timeout: float = 300) -> dict:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        record = agent.process(run_id)
        if record.ended_at is not None:
            return record.to_json()
        time.sleep(0.2)
    raise AssertionError(f"run {run_id} did not end")


def _run(argv: list[str], env: dict[str, str], out: Path) -> dict:
    proc = subprocess.run(
        argv, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600
    )
    data = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    assert proc.returncode == 0 and "error" not in data, (data.get("error"), proc.stdout[-3000:], proc.stderr[-3000:])
    data["_stdout"] = proc.stdout
    return data


@pytest.mark.slow
@pytest.mark.network
def test_two_shots_in_blender(blender, probe, wheels, tmp_path, monkeypatch):
    install, result = probe
    target = Target(result.python_minor, result.python_platform)
    common = ["tgzr.dcc.blender"]  # what the dcc module contribution adds
    # this repository's versions are pre-releases: pin them so PyPI's releases are not picked
    pins = [f"{w.name.split('-')[0].replace('_', '.')}=={w.name.split('-')[1]}" for w in wheels.glob("*.whl")]
    lock_a = compile_lock(
        [*common, "tgzr.dcc.blender[example]", "six", "numpy"],  # numpy is provided: constrained, not locked
        target,
        indexes=["https://pypi.org/simple"],
        find_links=[str(wheels)],
        provided=result.provided,
        constraints=pins,
        spec_hash="spec-sh010",
    )
    lock_b = compile_lock(
        [*common, "iniconfig"],
        target,
        indexes=["https://pypi.org/simple"],
        find_links=[str(wheels)],
        provided=result.provided,
        constraints=pins,
        spec_hash="spec-sh020",
    )
    assert lock_a.lock_hash != lock_b.lock_hash
    assert "\nnumpy==" not in lock_a.text and "numpy==" + result.provided["numpy"] in lock_a.text  # header
    org = FakeOrg()
    agent_api = FakeAgent()
    try:
        org.add_context(
            "sh010", lock_a.lock_hash, lock_a.text, interpreter="~=5.3.0", env={"TGZR_DCC_PLUGINS": "example"}
        )
        org.add_context("sh020", lock_b.lock_hash, lock_b.text, interpreter="~=5.3.0")
        store = MemoryTokenStore()
        store.save(org.url, Tokens(access_token="tok", expires_at=9e12, refresh_token="r"))
        home = tmp_path / "home"
        agent = Agent(home, broker=TokenBroker(home / "agent" / "locks", store=store), builder=UvBuilder(), url="x")
        agent.publisher_policy.approve("https://pypi.org/simple", "pypi")  # the locks' index, as 'tgzr approve'
        monkeypatch.setenv("TGZR_DCC_BLENDER_PATHS", str(blender))
        monkeypatch.setenv("UV_FIND_LINKS", str(wheels))  # the org's index serving this repository's wheels
        # this Blender only (the launchers environment would find the standard installs too)
        agent.launcher_catalog_override = lambda _org, _entity: build_catalog(
            {"blender": BlenderLauncher(patterns=[])}, ProbeCache(home)
        )

        plan_a = agent.prepare_run(org.url, "sh010", "dcc:blender", [])
        plan_b = agent.prepare_run(org.url, "sh020", "dcc:blender", [])
        site_a, site_b = Path(plan_a.env["TGZR_DCC_SITE"]), Path(plan_b.env["TGZR_DCC_SITE"])
        assert site_a != site_b
        assert (site_a / "six.py").is_file() and not (site_b / "six.py").exists()
        assert (site_b / "iniconfig").is_dir() and not (site_a / "iniconfig").exists()
        for site in (site_a, site_b):
            assert (site / "tgzr" / "dcc" / "blender" / "__init__.py").is_file()
            assert not (site / "numpy").exists()  # provided packages are left alone
        assert plan_a.argv[0] == str(blender) and plan_a.argv[-2] == "--python"
        assert Path(plan_a.argv[-1]) == site_a.parent / "tgzr_bootstrap.py"
        assert "PYTHONPATH" not in plan_a.env or str(site_a) not in plan_a.env["PYTHONPATH"]

        sh020_file, sh010_file = tmp_path / "sh020.blend", tmp_path / "sh010.blend"
        env_b = {
            **plan_b.env,
            "TGZR_AGENT_URL": agent_api.url,
            "TGZR_TEST_STEP": "save",
            "TGZR_TEST_FILE": str(sh020_file),
            "TGZR_TEST_OUT": str(tmp_path / "b.json"),
        }
        b = _run(_headless(plan_b.argv, HERE / "run_in_blender.py"), env_b, tmp_path / "b.json")
        assert Path(b["sys_path0"]) == site_b and b["lock_hash"] == lock_b.lock_hash
        assert json.loads(b["stamp"])["entity_id"] == "sh020"

        env_a = {
            **plan_a.env,
            "TGZR_AGENT_URL": agent_api.url,
            "TGZR_TEST_STEP": "main",
            "TGZR_TEST_FILE": str(sh010_file),
            "TGZR_TEST_OTHER_FILE": str(sh020_file),
            "TGZR_TEST_PLUGINS": str(_plugins_folder(tmp_path)),
            "TGZR_TEST_OUT": str(tmp_path / "a.json"),
        }
        a = _run(_headless(plan_a.argv, HERE / "run_in_blender.py"), env_a, tmp_path / "a.json")
        assert a["python"].startswith("3.13.") and a["blender"].startswith("5.3.")
        assert Path(a["sys_path0"]) == site_a and a["lock_hash"] == lock_a.lock_hash
        assert a["menu_registered"] is True
        # provided numpy is Blender's own
        assert a["numpy"][0] == result.provided["numpy"] and not a["numpy"][1].startswith(str(site_a))
        # the example plugin, enabled by the spec's env
        assert {p["name"]: p["state"] for p in a["plugins_at_start"]} == {"example": "loaded"}
        assert [m[0] for m in a["menu_at_start"]] == ["Context tasks", "Mark done...", "Submit render"]
        assert a["example_ops"] is True and a["example_ops_after_unload"] is False
        # register, unregister, refused
        states = {p["name"]: (p["state"], p["reason"]) for p in a["plugins"]}
        assert states["hello"] == ("loaded", "")
        assert states["broken"][0] == "refused" and "broken on purpose" in states["broken"][1]
        assert states["svc_user"] == ("loaded", "")  # its service from a tgzr.edge.services package
        assert a["service_hello"] == "hello from demo in sh010"
        # the default DCC services (V3-D53), in background mode
        svc = a["services"]
        assert svc["classes"] == ["BlenderWorkFiles", "BlenderUI"] and svc["missing"] == ["frames"]
        assert svc["answers"] == [{"frames": 10, "quality": "draft"}, {"frames": 12, "quality": "final"}]
        assert svc["new_current"] == "None"  # is_modified: background Blender does not track changes
        assert Path(svc["saved"]) == sh010_file and json.loads(svc["stamp"])["entity_id"] == "sh010"
        assert svc["open_other"] == ["relaunch", "None"]
        assert svc["open_own"][0] == "same" and Path(svc["open_own"][1]) == sh010_file
        assert a["workfiles_after_prod"] == "StudioFiles"
        # entities as collections (V3-D64)
        nm = a["naming"]
        assert nm["names"] == ["bob-2", ["chars"]] and nm["again"] is True and nm["back"] == [True, "2"]
        assert "'bob' is already elsewhere in this file" in nm["taken"]
        assert 'TGZR_NOTIFY:{"level": "warning", "message": "hello from the test"}' in a["_stdout"]
        assert 'TGZR_PROGRESS:{"title": "Building", "done": 1, "total": 3, "message": "one"}' in a["_stdout"]
        assert a["hello_registered"] is True and a["hello_after_unload"] is False
        assert ["Hello", "tgzr.test_hello"] in a["menu"] and a["menu_after_unload"] == []
        # context written on save
        stamp = json.loads(a["stamp"])
        assert stamp == {"org": org.url, "entity_id": "sh010", "lock_hash": lock_a.lock_hash, "entity": "sh010"}
        # SH020's file in SH010's Blender: relaunch offered and sent to the agent
        assert a["other_decision"]["kind"] == "relaunch" and a["other_decision"]["stamp"]["entity_id"] == "sh020"
        assert a["relaunch"] == ["FINISHED"]
        [run] = agent_api.runs
        assert run["entity_id"] == "sh020" and run["profile"] == "dcc:blender" and run["dcc"] == "blender"
        assert [Path(f) for f in run["argv"]] == [sh020_file]
        assert a["own_decision"]["kind"] == "same" and a["handlers_survive_loads"] is True

        # the agent turns that relaunch into a Blender in SH020's environment with the file
        relaunch = agent.prepare_run(run["org"], run["entity_id"], run["profile"], run["argv"], dcc=run["dcc"])
        assert relaunch.env["TGZR_DCC_SITE"] == str(site_b)
        assert relaunch.argv[:2] == [str(blender), str(sh020_file)]
        # and that Blender, started with the file, sees nothing to relaunch
        env_r = {
            **relaunch.env,
            "TGZR_AGENT_URL": agent_api.url,
            "TGZR_TEST_STEP": "save",
            "TGZR_TEST_FILE": str(sh020_file),
            "TGZR_TEST_OUT": str(tmp_path / "r.json"),
        }
        r = _run(_headless(relaunch.argv, HERE / "run_in_blender.py"), env_r, tmp_path / "r.json")
        assert r["start_decision"]["kind"] == "same" and Path(r["sys_path0"]) == site_b
        agent.wait_all(1)
        # V3-D52: background runs with an entry point, through the agent
        batch, _ = agent.run(
            org.url,
            "sh010",
            "dcc:blender",
            [str(sh010_file)],
            background=True,
            entry="tgzr.dcc.blender.example:batch_info",
        )
        done = _wait_run(agent, batch.id)
        assert done["exit_code"] == 0, Path(done["output"]).read_text()[-3000:]
        info = json.loads(Path(done["result"]).read_text())
        assert info["entity"] == "sh010" and info["lock_hash"] == lock_a.lock_hash and info["background"] is True
        assert Path(info["file"]) == sh010_file and "example" in info["plugins"]
        failing, _ = agent.run(
            org.url, "sh010", "dcc:blender", [], background=True, entry="tgzr.dcc.blender.example:no_such_entry"
        )
        done = _wait_run(agent, failing.id)
        assert done["exit_code"] == 1 and "AttributeError" in Path(done["output"]).read_text()
        other, _ = agent.run(  # another lock hash's file: the decision is in the output, nothing waits
            org.url,
            "sh010",
            "dcc:blender",
            [str(sh020_file)],
            background=True,
            entry="tgzr.dcc.blender.example:batch_info",
        )
        done = _wait_run(agent, other.id)
        output = Path(done["output"]).read_text()
        assert done["exit_code"] == 0 and "TGZR_OPEN_DECISION:" in output and '"relaunch"' in output
    finally:
        agent_api.stop()
        org.stop()


def test_bootstrap_refuses_another_interpreter(blender, tmp_path):
    """A lock resolved for another Python stops the bootstrap with a sentence."""
    env_dir = tmp_path / "env"
    (env_dir / "site").mkdir(parents=True)
    (env_dir / "lock.txt").write_text("# tgzr-lock 1\n# target: 3.11 x86_64-pc-windows-msvc\n")
    bootstrap = ROOT / "packages" / "tgzr.dcc.core" / "src" / "tgzr" / "dcc" / "core" / "bootstrap.py"
    proc = subprocess.run(
        [str(blender), "-b", "--factory-startup", "--python-exit-code", "1", "--python", str(bootstrap)],
        env={**os.environ, "TGZR_DCC_SITE": str(env_dir / "site"), "TGZR_DCC_NAME": "blender"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    assert proc.returncode == 1
    assert "built for Python 3.11" in proc.stdout + proc.stderr


@pytest.mark.slow
@pytest.mark.network
def test_the_launchers_environment_finds_blender(blender, wheels, tmp_path, monkeypatch):
    """V3-D60: the agent builds the org's `launchers` lock (tgzr.dcc.blender from this
    repository's wheels) for this computer, runs the launcher probe in it and reads the catalog."""
    from tgzr.edge.agent.agent import host_target
    from tgzr.edge.agent.dcc import catalog_for_lock, farm_dccs

    host = host_target()
    pins = [f"{w.name.split('-')[0].replace('_', '.')}=={w.name.split('-')[1]}" for w in wheels.glob("*.whl")]
    lock = compile_lock(
        ["tgzr.dcc.blender"],
        Target(host["python_version"], host["python_platform"]),
        indexes=["https://pypi.org/simple"],
        find_links=[str(wheels)],
        constraints=pins,
        spec_hash="spec-launchers",
    )
    home = tmp_path / "home"
    agent = Agent(home, broker=TokenBroker(home / "agent" / "locks", store=MemoryTokenStore()), builder=UvBuilder())
    agent.publisher_policy.approve("https://pypi.org/simple", "pypi")
    monkeypatch.setenv("TGZR_DCC_BLENDER_PATHS", str(blender))
    monkeypatch.setenv("UV_FIND_LINKS", str(wheels))
    catalog = catalog_for_lock(agent, "https://org.test", lock.lock_hash, lock.text)
    entry = catalog.launchers["blender"]
    ours = [i for i in entry.installs if Path(i.executable) == blender]
    assert ours and ours[0].probe is not None and ours[0].probe.dcc_version.startswith("5.3")
    assert ours[0].launch.argv[-2:] == ["--python", "{bootstrap}"]
    assert any(d["version"].startswith("5.3") for d in farm_dccs(catalog))
