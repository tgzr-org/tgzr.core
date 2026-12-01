"""tgzr.dcc.core with fakes (dcc.md "Tests": the probe, the bootstrap, plugin
register and unregister, a refused plugin, relaunch on a different lock hash)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from importlib.metadata import EntryPoint
from pathlib import Path

import pytest
from dcc_fakes import FakeAgent, FakeLauncher, GoodPlugin
from tgzr.dcc.core import ContextStamp, DccContext, EntityRef, decide_open
from tgzr.dcc.core.bootstrap import BootstrapError, check_lock_header, interpreter_target
from tgzr.dcc.core.launcher import DccInstall, DccProbe, ProbeFailed, parse_probe_output
from tgzr.dcc.core.plugins import load_plugins, unload_plugins
from tgzr.dcc.core.registry import DccNotInstalled, ProbeCache, choose_install, place_bootstrap
from tgzr.dcc.core.runtime import AgentLink

# -- the probe ----------------------------------------------------------------------------


@pytest.fixture
def fake_dcc(tmp_path):
    exe = tmp_path / "fakedcc-5.3" / "fakedcc.exe"
    exe.parent.mkdir()
    exe.write_text("")
    return FakeLauncher({exe: "5.3.0"}), exe


def test_probe_reads_the_interpreter_and_its_distributions(fake_dcc):
    desc, exe = fake_dcc
    probe = desc.probe(DccInstall(name="fakedcc", executable=exe))
    assert probe.python_version == ".".join(map(str, sys.version_info[:3]))
    assert probe.python_minor == ".".join(map(str, sys.version_info[:2]))
    assert probe.python_platform == interpreter_target()[1]
    assert Path(probe.python_executable) == Path(sys.executable)
    assert "pydantic" in probe.provided and probe.provided["pydantic"]
    assert probe.dcc_version == "5.3.0"


def test_probe_output_is_found_among_the_dcc_noise():
    out = 'Blender 5.3.0\nfoo\nTGZR_DCC_PROBE:{"dcc_version": null, "python_version": "3.13.1", "python_platform": "x86_64-pc-windows-msvc", "provided": {"numpy": "2.3.4"}}\nBlender quit\n'
    probe = parse_probe_output(out, dcc_version="5.3")
    assert probe.dcc_version == "5.3" and probe.provided == {"numpy": "2.3.4"} and probe.python_minor == "3.13"
    with pytest.raises(ProbeFailed, match="printed no result"):
        parse_probe_output("Error: crashed\n")


def test_probes_are_cached_per_executable_and_mtime(fake_dcc, tmp_path):
    desc, exe = fake_dcc
    cache = ProbeCache(tmp_path / "home")
    install = desc.find_installs()[0]
    first = cache.probe(desc, install)
    assert cache.probe(desc, install) == first and desc.probes == 1
    files = list((tmp_path / "home" / "dcc" / "fakedcc").glob("*.json"))
    assert len(files) == 1 and json.loads(files[0].read_text())["executable"] == str(exe)
    st = exe.stat()
    os.utime(exe, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))  # the DCC was updated
    cache.probe(desc, install)
    assert desc.probes == 2


# -- the launcher catalog (V3-D60) ----------------------------------------------------------


class BrokenFinder(FakeLauncher):
    name = "broken"

    def find_installs(self):
        raise OSError("disk gone")


def test_the_catalog_lists_installs_probes_and_launch_recipes(fake_dcc, tmp_path):
    from tgzr.dcc.core.catalog import LauncherCatalog, build_catalog
    from tgzr.dcc.core.launcher import fill_recipe

    desc, exe = fake_dcc
    catalog = build_catalog({"fakedcc": desc, "broken": BrokenFinder({})}, ProbeCache(tmp_path / "home"), errors=["x"])
    assert catalog.errors == ["x"]
    assert catalog.launchers["broken"].installs == [] and "disk gone" in catalog.launchers["broken"].errors[0]
    entry = catalog.launchers["fakedcc"]
    assert (entry.title, entry.kind, entry.paths_env_var) == ("FakeDCC", "dcc", "TGZR_DCC_FAKEDCC_PATHS")
    [(install, probe)] = entry.probed()
    assert install.executable == exe and install.name == "fakedcc" and probe.dcc_version == "5.3.0"
    recipe = entry.recipe(exe)
    assert recipe.argv == [sys.executable, "{bootstrap}", "{files}"]
    assert recipe.background_argv == [sys.executable, "--background", "{bootstrap}", "{files}"]
    a, b = tmp_path / "a", tmp_path / "b"
    argv, env = fill_recipe(recipe, bootstrap=tmp_path / "boot.py", site=tmp_path / "site", files=[a, b])
    assert argv == [sys.executable, str(tmp_path / "boot.py"), str(a), str(b)]
    assert env == {"TGZR_DCC_SITE": str(tmp_path / "site"), "TGZR_DCC_NAME": "fakedcc"}
    # JSON both ways (the agent reads what the probe wrote), fresh until the DCC changes
    again = LauncherCatalog.model_validate_json(catalog.model_dump_json())
    assert again == catalog and again.fresh()
    st = exe.stat()
    os.utime(exe, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    assert not again.fresh()


def test_a_recipe_the_sentinels_cannot_express_is_refused(tmp_path):
    from tgzr.dcc.core.launcher import DccInstall as Install

    class SecondFileOnly(FakeLauncher):
        def launch_argv(self, install, bootstrap, files, *, background=False):
            return [sys.executable, str(files[-1])]

    with pytest.raises(ValueError, match="override launch_recipe"):
        SecondFileOnly({}).launch_recipe(Install(name="fakedcc", executable=tmp_path / "x"))


def test_the_probe_program_writes_the_catalog(fake_dcc, tmp_path, monkeypatch, capsys):
    from tgzr.dcc.core import probe as probe_mod

    desc, exe = fake_dcc
    monkeypatch.setattr(probe_mod, "launchers", lambda: ({"fakedcc": desc}, ["other (x:y): ImportError: nope"]))
    out = tmp_path / "out" / "catalog.json"
    assert probe_mod.main(["--home", str(tmp_path / "home"), "--out", str(out)]) == 0
    data = json.loads(out.read_text())
    assert data["format"] == 1 and data["launchers"]["fakedcc"]["installs"][0]["executable"] == str(exe)
    assert "ImportError: nope" in capsys.readouterr().err


# -- choosing the install -------------------------------------------------------------------


def _probed(*versions: str) -> list[tuple[DccInstall, DccProbe]]:
    return [
        (
            DccInstall(name="blender", executable=Path(f"/b/{v}/blender")),
            DccProbe(dcc_version=v, python_version="3.13.9", python_platform="x86_64-pc-windows-msvc"),
        )
        for v in versions
    ]


def test_the_highest_install_in_range_is_chosen():
    chosen = choose_install(_probed("5.2.1", "5.3.0", "5.3.2", "5.4.0"), "~=5.3.0")
    assert chosen.probe.dcc_version == "5.3.2"
    assert choose_install(_probed("5.2.1", "5.4.0"), "").probe.dcc_version == "5.4.0"
    assert choose_install(_probed("5.3.0", "5.3.2", "5.4.0"), "5.3").probe.dcc_version == "5.3.2"  # bare: 5.3.*
    assert choose_install(_probed("5.3.0", "5.3.2"), "5.3.0").probe.dcc_version == "5.3.0"
    with pytest.raises(DccNotInstalled, match="not a version range"):
        choose_install(_probed("5.3.0"), "~=five")


def test_no_install_in_range_is_refused_with_a_sentence():
    with pytest.raises(DccNotInstalled) as e:
        choose_install(_probed("5.4.0", "5.2.1"), "~=5.3.0", what="SH010", title="Blender")
    assert str(e.value) == "SH010 needs Blender ~=5.3.0; installed: 5.2.1, 5.4.0"


# -- the bootstrap ---------------------------------------------------------------------------


def test_the_lock_header_must_match_the_interpreter():
    version, plat = interpreter_target()
    check_lock_header(f"# tgzr-lock 1\n# target: {version} {plat}\nsix==1.0\n")
    with pytest.raises(BootstrapError, match="built for Python 2.7"):
        check_lock_header(f"# target: 2.7 {plat}\n")
    with pytest.raises(BootstrapError, match="on riscv64"):
        check_lock_header(f"# target: {version} riscv64-unknown-linux-gnu\n")
    check_lock_header("six==1.0\n")  # no header: nothing to check


def _fake_env(tmp_path: Path, lock_target: str | None = None) -> Path:
    """An environment folder as the agent builds it: lock.txt, site/ with a fake
    integration ``tgzr.dcc.fakedcc`` and plugins declared by a dist-info."""
    env = tmp_path / "env"
    site = env / "site"
    integ = site / "tgzr" / "dcc" / "fakedcc"
    integ.mkdir(parents=True)
    version, plat = interpreter_target()
    (env / "lock.txt").write_text(f"# tgzr-lock 1\n# target: {lock_target or version} {plat}\nsix==1.0\n")
    (integ / "__init__.py").write_text(
        textwrap.dedent(
            """
            import json, os, sys
            def install(rt):
                rt.ctx.menu("Built-in", "fake.builtin")
            def refresh(rt):
                with open(os.environ["FAKE_OUT"], "w") as f:
                    json.dump({
                        "sys_path0": sys.path[0],
                        "lock_hash": rt.ctx.lock_hash,
                        "entity": rt.ctx.entity.id,
                        "plugins": [p.to_json() for p in rt.plugins],
                        "menu": [m.label for m in rt.ctx.menu_items],
                    }, f)
            """
        )
    )
    (site / "fake_plugins.py").write_text(
        textwrap.dedent(
            """
            from tgzr.dcc.core.plugins import DccPlugin
            class Hello(DccPlugin):
                name = "hello"
                def register(self, ctx):
                    ctx.menu("Hello", "fake.hello")
            class Boom(DccPlugin):
                name = "boom"
                def register(self, ctx):
                    raise RuntimeError("boom at register")
            """
        )
    )
    dist = site / "fake_plugins-1.0.dist-info"
    dist.mkdir()
    (dist / "METADATA").write_text("Metadata-Version: 2.1\nName: fake-plugins\nVersion: 1.0\n")
    (dist / "entry_points.txt").write_text(
        "[tgzr.dcc.fakedcc.plugins]\nhello = fake_plugins:Hello\nboom = fake_plugins:Boom\nmissing = fake_missing:Nope\n"
    )
    return env


def _run_bootstrap(env: Path, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    bootstrap = place_bootstrap(env)
    assert bootstrap == env / "tgzr_bootstrap.py" and bootstrap.is_file()
    child = {
        **os.environ,
        "TGZR_DCC_SITE": str(env / "site"),
        "TGZR_DCC_NAME": "fakedcc",
        "TGZR_ORG": "http://org.test",
        "TGZR_CONTEXT": "sh010",
        "TGZR_LOCK_HASH": "hash-a",
        "FAKE_OUT": str(tmp_path / "out.json"),
    }
    for name in ("TGZR_AGENT_URL", "TGZR_AGENT_SECRET", "TGZR_DCC_BOOTSTRAPPED", "TGZR_DCC_PLUGINS"):
        child.pop(name, None)
    # -I: the DCC's interpreter does not see this repository; site/ and the stdlib only
    return subprocess.run([sys.executable, str(bootstrap)], env=child, capture_output=True, text=True, cwd=tmp_path)


def test_bootstrap_loads_the_integration_and_contains_failing_plugins(tmp_path):
    env = _fake_env(tmp_path)
    proc = _run_bootstrap(env, tmp_path)
    assert proc.returncode == 0, proc.stderr
    out = json.loads((tmp_path / "out.json").read_text())
    assert Path(out["sys_path0"]) == env / "site"
    assert out["lock_hash"] == "hash-a" and out["entity"] == "sh010"
    states = {p["name"]: (p["state"], p["reason"]) for p in out["plugins"]}
    assert states["hello"] == ("loaded", "")
    assert states["boom"][0] == "refused" and "boom at register" in states["boom"][1]
    assert states["missing"][0] == "refused" and "import failed" in states["missing"][1]
    assert out["menu"] == ["Built-in", "Hello"]


def test_bootstrap_stops_on_another_interpreter(tmp_path):
    env = _fake_env(tmp_path, lock_target="2.7")
    proc = _run_bootstrap(env, tmp_path)
    assert proc.returncode != 0
    assert "built for Python 2.7" in proc.stderr
    assert not (tmp_path / "out.json").exists()


def test_place_bootstrap_refreshes_a_stale_copy(tmp_path):
    (tmp_path / "tgzr_bootstrap.py").write_text("old")
    path = place_bootstrap(tmp_path)
    assert "def main(" in path.read_text()


# -- plugins ----------------------------------------------------------------------------------


def _ep(name: str, value: str, group: str = "tgzr.dcc.fakedcc.plugins") -> EntryPoint:
    return EntryPoint(name=name, value=value, group=group)


def _ctx() -> DccContext:
    return DccContext(dcc="fakedcc", org="http://org.test", entity=EntityRef("sh010"), lock_hash="hash-a")


def test_plugins_register_and_unregister():
    ctx = _ctx()
    GoodPlugin.unregistered = 0
    records = load_plugins("g", ctx, eps=[_ep("good", "dcc_fakes:GoodPlugin")], enabled=set())
    assert [(r.name, r.state) for r in records] == [("good", "loaded")]
    assert [(m.label, m.owner) for m in ctx.menu_items] == [("Do good", "good")]
    unload_plugins(records, ctx)
    assert GoodPlugin.unregistered == 1 and getattr(GoodPlugin, "cleaned", False)
    assert ctx.menu_items == [] and records[0].state == "disabled"


def test_refused_plugins_are_listed_with_their_reason():
    ctx = _ctx()
    records = load_plugins(
        "g",
        ctx,
        eps=[
            _ep("broken", "dcc_fakes:BrokenRegisterPlugin"),
            _ep("future", "dcc_fakes:FutureApiPlugin"),
            _ep("notaplugin", "dcc_fakes:NOT_A_PLUGIN"),
            _ep("gone", "dcc_no_such_module:Plugin"),
            _ep("good", "dcc_fakes:GoodPlugin"),
        ],
        enabled=set(),
    )
    by = {r.name: r for r in records}
    assert by["broken"].state == "refused" and "cannot register" in by["broken"].reason
    assert by["future"].state == "refused" and "needs dcc_api >=2,<3" in by["future"].reason
    assert by["notaplugin"].state == "refused" and "not a DccPlugin" in by["notaplugin"].reason
    assert by["gone"].state == "refused" and "import failed" in by["gone"].reason
    assert by["good"].state == "loaded"
    assert [m.label for m in ctx.menu_items] == ["Do good"]  # the broken plugin's entry was undone


def test_opt_in_plugins_need_the_context_to_enable_them():
    eps = [_ep("optin", "dcc_fakes:OptInPlugin")]
    assert load_plugins("g", _ctx(), eps=eps, enabled=set())[0].state == "disabled"
    assert load_plugins("g", _ctx(), eps=eps, enabled={"optin"})[0].state == "loaded"


# -- one context per process ------------------------------------------------------------------


def test_opening_a_file_from_another_lock_hash_offers_a_relaunch():
    sh020 = ContextStamp("http://org.test", "sh020", "hash-b", "PRJ / SH020")
    assert decide_open("hash-a", None).kind == "unstamped"
    assert decide_open("hash-a", ContextStamp("http://org.test", "sh011", "hash-a")).kind == "same"
    decision = decide_open("hash-a", sh020)
    assert decision.offers_relaunch and "Relaunch in PRJ / SH020?" in decision.message
    assert ContextStamp.from_json(sh020.to_json()) == sh020
    assert ContextStamp.from_json("not json") is None


def test_relaunch_asks_the_agent_for_a_new_process():
    agent = FakeAgent()
    try:
        ctx = _ctx()
        ctx.agent = AgentLink(agent.url, "secret")
        sh020 = ContextStamp("http://org.test", "sh020", "hash-b")
        assert ctx.relaunch(sh020, ["C:/work/sh020.blend"])["id"] == "run1"
        assert agent.runs == [
            {
                "org": "http://org.test",
                "entity_id": "sh020",
                "profile": "dcc:fakedcc",
                "dcc": "fakedcc",
                "argv": ["C:/work/sh020.blend"],
                "detach": True,
            }
        ]
        assert ctx.deep_link() == "tgzr://org.test/context/sh010"
    finally:
        agent.stop()


def test_without_the_agent_there_is_no_session():
    with pytest.raises(RuntimeError, match="not started by the TGZR agent"):
        _ctx().session  # noqa: B018


# -- the org side ----------------------------------------------------------------------------


def test_the_module_adds_the_integration_to_dcc_profiles():
    from tgzr.dcc.core.org_module import integration_requirements, module
    from tgzr.libs.package_management.resolve import Target
    from tgzr.orgs.org.modules.api import EnvContext

    target = Target(python_version="3.13", python_platform="x86_64-pc-windows-msvc")
    assert integration_requirements(EnvContext("dcc:blender", target, dcc_name="blender")) == ["tgzr.dcc.blender"]
    assert integration_requirements(EnvContext("python", target)) == []
    assert module.namespace == "dcc" and module.environment_requirements is integration_requirements


# -- the entity (V3-D51) ----------------------------------------------------------------------


def test_entity_ref_is_the_contracts():
    import tgzr.dcc.core.runtime as runtime
    from tgzr.orgs.contract.builtins import entities

    assert EntityRef is runtime.EntityRef is entities.EntityRef


class _PathSession:
    def __init__(self, rows: list[object] | Exception) -> None:
        self.rows = rows

    def query(self, ref: object, params: dict[str, str]) -> list[object]:
        if isinstance(self.rows, Exception):
            raise self.rows
        return self.rows


def test_a_context_from_the_environment_resolves_its_entity():
    from tgzr.orgs.contract.builtins.entities import EntityRow

    def row(id: str, type: str, code: str, name: str) -> EntityRow:
        return EntityRow(
            id=id, type=type, code=code, name=name, parent_id=None, path="", depth=0, status="", archived=False
        )

    chain = [row("p", "project", "PX", "Project X"), row("sh", "shot", "SH010", "Opening")]
    env = {"TGZR_ORG": "http://org.test", "TGZR_CONTEXT": "sh", "TGZR_LOCK_HASH": "hash-a"}
    ctx = DccContext.from_env("fakedcc", env, _session=_PathSession(chain))
    assert ctx.entity == EntityRef("sh") and ctx.entity.label == "sh"
    assert ctx.resolve_entity() == EntityRef("sh", "shot", "SH010", "PX / SH010", "Opening")
    assert ctx.stamp().entity_label == "PX / SH010"


def test_an_unresolved_entity_is_kept_with_a_warning():
    env = {"TGZR_ORG": "http://org.test", "TGZR_CONTEXT": "sh", "TGZR_LOCK_HASH": "hash-a"}
    ctx = DccContext.from_env("fakedcc", env, _session=_PathSession(ConnectionError("offline")))
    assert ctx.resolve_entity() == EntityRef("sh")
    assert ctx.warnings == ["could not read the context's path from the org: offline"]


# -- entry points (V3-D52) --------------------------------------------------------------------


def _fake_integration(name: str, *, background: bool):
    import sys
    import types

    mod = types.ModuleType(f"tgzr.dcc.{name}")
    calls: dict[str, object] = {}
    mod.is_background = lambda: background  # type: ignore[attr-defined]
    mod.exit = lambda rt, code: calls.setdefault("exit", code)  # type: ignore[attr-defined]
    mod.schedule = lambda fn: calls.setdefault("scheduled", fn)  # type: ignore[attr-defined]
    sys.modules[mod.__name__] = mod
    return mod, calls


@pytest.fixture
def entry_env(tmp_path, monkeypatch):
    from tgzr.dcc.core import runtime

    runtime.reset()
    yield {
        "TGZR_ORG": "http://org.test",
        "TGZR_CONTEXT": "sh010",
        "TGZR_LOCK_HASH": "hash-a",
        "TGZR_RUN_STATUS": str(tmp_path / "status.json"),
        "TGZR_RUN_RESULT": str(tmp_path / "result.json"),
    }
    runtime.reset()


def test_a_background_entry_runs_after_the_plugins_then_exits_with_its_code(entry_env, tmp_path):
    import json

    from tgzr.dcc.core import runtime

    _, calls = _fake_integration("entrybg", background=True)
    rt = runtime.start("entrybg", environ={**entry_env, "TGZR_DCC_ENTRY": "dcc_entries:batch"}, resolve=False)
    assert calls["exit"] == 5 and rt.entry_exit_code == 5
    assert json.loads((tmp_path / "result.json").read_text()) == {"entity": "sh010", "lock_hash": "hash-a"}
    assert json.loads((tmp_path / "status.json").read_text())["exit_code"] == 5


def test_a_gui_entry_waits_for_the_gui_and_the_session_stays(entry_env):
    from tgzr.dcc.core import runtime

    _, calls = _fake_integration("entrygui", background=False)
    rt = runtime.start("entrygui", environ={**entry_env, "TGZR_DCC_ENTRY": "dcc_entries:batch"}, resolve=False)
    assert "exit" not in calls and rt.entry_exit_code is None  # not run yet
    calls["scheduled"]()  # type: ignore[operator]  # the GUI is ready
    assert rt.entry_exit_code == 5 and "exit" not in calls


def test_a_failing_entry_ends_with_code_1(entry_env, capsys):
    from tgzr.dcc.core import runtime

    _, calls = _fake_integration("entryboom", background=True)
    runtime.start("entryboom", environ={**entry_env, "TGZR_DCC_ENTRY": "dcc_entries:boom"}, resolve=False)
    assert calls["exit"] == 1 and "ValueError: no scene" in capsys.readouterr().err
