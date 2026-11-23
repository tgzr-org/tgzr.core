"""Running a dcc:<name> profile through a descriptor (dcc.md "Launching"), with a
fake DCC that is this Python."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from dcc_fakes import FakeDescriptor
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
    desc = FakeDescriptor(installs)
    agent.dcc_descriptors = {"fakedcc": desc}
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
    with pytest.raises(LookupError, match="no tgzr integration for 'maya'"):
        agent.prepare_run(fake_org.url, "sh010", "dcc:maya", [])


def test_the_api_answers_409_when_the_dcc_is_missing(agent, fake_org, fake_dcc):
    from tgzr.edge.agent.api import _error  # pyright: ignore[reportPrivateUsage]

    assert _error(DccNotInstalled("SH010 needs Blender ~=5.3.0; installed: none")).status_code == 409
