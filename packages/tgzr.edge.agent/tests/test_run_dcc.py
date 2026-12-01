"""Running a dcc:<name> profile through a launcher (dcc.md "Launching", V3-D60), with a
fake DCC that is this Python."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from dcc_fakes import FakeLauncher, use_launchers
from tgzr.dcc.core.registry import DccNotInstalled

H_A = "a" * 64
H_B = "b" * 64


@pytest.fixture
def fake_dcc(agent, tmp_path):
    installs = {}
    for version in ("5.2.1", "5.3.0", "5.4.0"):
        exe = tmp_path / f"fakedcc-{version}" / "fakedcc.exe"
        exe.parent.mkdir()
        exe.write_text("")
        installs[exe] = version
    desc = FakeLauncher(installs)
    use_launchers(agent, {"fakedcc": desc})
    return desc, installs


def test_a_dcc_run_launches_the_executable_with_the_bootstrap(agent, fake_org, builder, fake_dcc, tmp_path):
    desc, installs = fake_dcc
    fake_org.add_context("sh010", H_A, interpreter="~=5.3.0")
    plan = agent.prepare_run(fake_org.url, "sh010", "dcc:fakedcc", [str(tmp_path / "sh010.blend")])
    info = agent.store.get(H_A)
    assert info is not None and info.kind == "target" and Path(info.interpreter) == Path(sys.executable)
    bootstrap = info.path / "tgzr_bootstrap.py"
    assert plan.argv == [sys.executable, str(bootstrap), str(tmp_path / "sh010.blend")]
    assert (
        bootstrap.read_text()
        == (Path(sys.modules["tgzr.dcc.core.registry"].__file__).parent / "bootstrap.py").read_text()
    )  # type: ignore[arg-type]
    assert plan.env["TGZR_DCC_SITE"] == str(info.env_path) and plan.env["TGZR_DCC_NAME"] == "fakedcc"
    assert plan.env.get("PYTHONPATH") == os.environ.get("PYTHONPATH")  # the bootstrap, not PYTHONPATH
    for name in ("TGZR_ORG", "TGZR_CONTEXT", "TGZR_LOCK_HASH", "TGZR_AGENT_URL", "TGZR_AGENT_SECRET", "traceparent"):
        assert plan.env[name]
    assert plan.env["TGZR_LOCK_HASH"] == H_A
    # the org was asked with the probe's target and provided set
    params = fake_org.queries[-1]["params"]
    assert params["target"]["python_version"] == ".".join(map(str, sys.version_info[:2]))
    assert params["dcc_version"] in ("5.3.0", "5.4.0")
    assert "pydantic" in params["provided"]


def test_the_highest_install_in_the_spec_range_is_used(agent, fake_org, fake_dcc):
    desc, installs = fake_dcc
    fake_org.add_context("sh010", H_A, interpreter="~=5.3.0")
    plan = agent.prepare_run(fake_org.url, "sh010", "dcc:fakedcc", [])
    assert plan.record.argv[0] == sys.executable
    # 5.4.0 was asked first (highest), then 5.3.0 matched the range: same interpreter, one query
    assert [q["params"]["dcc_version"] for q in fake_org.queries] == ["5.4.0"]
    assert desc.probes == 3
    agent.prepare_run(fake_org.url, "sh010", "dcc:fakedcc", [])
    assert desc.probes == 3  # probes are cached in <home>/dcc


def test_no_install_in_range_is_refused(agent, fake_org, fake_dcc):
    fake_org.add_context("sh010", H_A, interpreter="~=5.5.0")
    with pytest.raises(DccNotInstalled, match=r"^sh010 needs FakeDCC ~=5.5.0; installed: 5.2.1, 5.3.0, 5.4.0$"):
        agent.prepare_run(fake_org.url, "sh010", "dcc:fakedcc", [])


def test_two_contexts_with_different_specs_get_their_own_environment(agent, fake_org, fake_dcc):
    fake_org.add_context("sh010", H_A, interpreter="~=5.3.0")
    fake_org.add_context("sh020", H_B, interpreter="~=5.3.0")
    a = agent.prepare_run(fake_org.url, "sh010", "dcc:fakedcc", [], dcc="fakedcc")
    b = agent.prepare_run(fake_org.url, "sh020", "dcc:fakedcc", [], dcc="fakedcc")
    assert a.env["TGZR_DCC_SITE"] != b.env["TGZR_DCC_SITE"]
    assert (a.env["TGZR_LOCK_HASH"], b.env["TGZR_LOCK_HASH"]) == (H_A, H_B)


def test_an_unknown_dcc_is_refused(agent, fake_org, fake_dcc):
    fake_org.add_context("sh010", H_A)
    with pytest.raises(
        LookupError, match=r"sh010 needs Maya: no launcher for 'maya' .*known DCCs: fakedcc.*tgzr\.dcc\.maya"
    ):
        agent.prepare_run(fake_org.url, "sh010", "dcc:maya", [])


def test_the_api_answers_409_when_the_dcc_is_missing(agent, fake_org, fake_dcc):
    from tgzr.edge.agent.api import _error  # pyright: ignore[reportPrivateUsage]

    assert _error(DccNotInstalled("SH010 needs Blender ~=5.3.0; installed: none")).status_code == 409


# -- the launchers environment (V3-D60): built from the org's lock, probed in a subprocess --------

H_L = "c" * 64


class WrapperBuilder:
    """Builds a "venv" whose python runs ``script`` (a shell wrapper around this Python)."""

    def __init__(self, script: str) -> None:
        self.script = script
        self.builds: list[str] = []

    def build(self, req, folder: Path, env, progress) -> None:
        self.builds.append(req.lock_hash)
        bindir = folder / "venv" / "bin"
        bindir.mkdir(parents=True)
        python = bindir / "python"
        python.write_text(self.script)
        python.chmod(0o755)


needs_sh = pytest.mark.skipif(sys.platform == "win32", reason="a shell wrapper stands for the venv's python")


@pytest.fixture
def launchers_agent(tmp_path, fake_org):
    from tgzr.edge.agent import Agent, TokenBroker
    from tgzr.orgs.connect import MemoryTokenStore, Tokens

    def make(script: str):
        store = MemoryTokenStore()
        store.save(fake_org.url, Tokens(access_token="tok", expires_at=9e12, refresh_token="r"))
        home = tmp_path / "home"
        builder = WrapperBuilder(script)
        agent = Agent(home, broker=TokenBroker(home / "agent" / "locks", store=store), builder=builder, url="x")
        return agent, builder

    return make


@needs_sh
def test_the_launchers_environment_is_probed_and_its_catalog_cached(launchers_agent, fake_org, monkeypatch):
    from tgzr.edge.agent import dcc

    agent, builder = launchers_agent(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    fake_org.add_context("sh010", H_L, profile="launchers")
    runs = []
    real = dcc.run_probe
    monkeypatch.setattr(dcc, "run_probe", lambda home, info, **kw: runs.append(info.lock_hash) or real(home, info))
    catalog = dcc.launcher_catalog(agent, fake_org.url, "sh010")
    assert builder.builds == [H_L] and runs == [H_L]
    assert fake_org.queries[-1]["params"]["profile"] == "launchers"
    assert catalog.launchers["blender"].kind == "dcc"  # this workspace's tgzr.dcc.blender, found by the probe
    assert (agent.home / "launchers" / f"{H_L}.json").is_file()
    assert dcc.latest_catalog(agent, fake_org.url) == catalog  # for this computer's farm jobs
    assert dcc.launcher_catalog(agent, fake_org.url, "sh010") == catalog and runs == [H_L]  # cached
    dcc.launcher_catalog(agent, fake_org.url, "sh010", refresh=True)
    assert runs == [H_L, H_L]


@needs_sh
def test_a_launchers_environment_without_the_probe_says_what_to_add(launchers_agent, fake_org):
    from tgzr.edge.agent import dcc

    agent, _builder = launchers_agent('#!/bin/sh\necho "python: No module named tgzr.dcc.core.probe" >&2\nexit 1\n')
    fake_org.add_context("sh010", H_L, profile="launchers")
    with pytest.raises(dcc.UnknownDcc, match=r"no launcher probe .*add a launcher package, e\.g\. tgzr\.dcc\.blender"):
        dcc.launcher_catalog(agent, fake_org.url, "sh010")


@needs_sh
def test_a_catalog_of_another_format_is_refused(launchers_agent, fake_org, tmp_path):
    from tgzr.edge.agent import dcc

    script = tmp_path / "probe.py"
    script.write_text(
        "import sys, pathlib; out = sys.argv[sys.argv.index('--out') + 1]\n"
        "pathlib.Path(out).write_text('{\"format\": 99}')\n"
    )
    agent, _builder = launchers_agent(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
    fake_org.add_context("sh010", H_L, profile="launchers")
    with pytest.raises(dcc.LauncherProbeFailed, match="format 99; this agent reads format 1"):
        dcc.launcher_catalog(agent, fake_org.url, "sh010")


def test_a_farm_node_without_a_catalog_is_told_to_report(agent, fake_org):
    from tgzr.edge.agent import dcc

    with pytest.raises(DccNotInstalled, match="run 'tgzr reactors report-dccs"):
        dcc.choose_dcc_for_lock(agent, fake_org.url, "blender", "# target: 3.13.0 x\n")
