"""Running in a context: the variables, the spec's env, tracking, offline."""

from __future__ import annotations

import json
import sys

import pytest
from tgzr.edge.agent import Offline

H = "c3" + "1" * 62
DUMP = (
    "import json, os, sys; "
    "keys = ['TGZR_ORG', 'TGZR_CONTEXT', 'TGZR_PROFILE', 'TGZR_LOCK_HASH', 'TGZR_AGENT_URL', 'TGZR_AGENT_SECRET', "
    "'traceparent', 'STUDIO', 'UNSET_ME', 'VIRTUAL_ENV']; "
    "json.dump({k: os.environ.get(k) for k in keys}, open(sys.argv[1], 'w'))"
)


def test_run_sets_the_context_variables(agent, fake_org, builder, tmp_path, monkeypatch):
    monkeypatch.setenv("UNSET_ME", "inherited")
    fake_org.add_context("task-42", H, env={"STUDIO": "acme", "UNSET_ME": None})
    out = tmp_path / "env.json"
    record, note = agent.run(fake_org.url, "task-42", "python", [sys.executable, "-c", DUMP, str(out)])
    assert note == ""
    assert record.popen is not None and record.popen.wait(30) == 0
    env = json.loads(out.read_text())
    assert env["TGZR_ORG"] == fake_org.url
    assert env["TGZR_CONTEXT"] == "task-42"
    assert env["TGZR_PROFILE"] == "python"
    assert env["TGZR_LOCK_HASH"] == H
    assert env["TGZR_AGENT_URL"] == "http://127.0.0.1:1"
    assert env["TGZR_AGENT_SECRET"] == record.secret and len(record.secret) > 20
    assert env["traceparent"].startswith("00-") and len(env["traceparent"]) == 55
    assert env["STUDIO"] == "acme" and env["UNSET_ME"] is None
    assert env["VIRTUAL_ENV"] == str(agent.store.folder(H) / "venv")
    # The org was asked with the broker's token, for this computer's target.
    query = fake_org.queries[0]
    assert query["query"] == "environments.context"
    assert query["params"]["entity_id"] == "task-42" and "python_platform" in query["params"]["target"]
    assert fake_org.tokens_seen[0] == "Bearer tok"
    assert builder.builds == [H]
    # Its secret names it while it runs, and is revoked once it exited.
    assert agent.secrets.check(record.secret).attrs["org"] == fake_org.url
    assert agent.processes() == [] and agent.secrets.check(record.secret) is None


def test_a_running_process_protects_its_environment(agent, fake_org):
    fake_org.add_context("e", H)
    record, _ = agent.run(fake_org.url, "e", "python", [sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert [p.id for p in agent.processes()] == [record.id]
        assert agent.in_use() == {H}
        assert agent.gc(budget_gb=0).removed == []
        assert agent.environments()[0]["in_use"] is True
    finally:
        assert record.popen is not None
        record.popen.kill()
        record.popen.wait()
    assert agent.in_use() == set()


def test_python_is_the_environment_interpreter(agent, fake_org):
    fake_org.add_context("e", H)
    plan = agent.prepare_run(fake_org.url, "e", "python", ["python", "-V"])
    assert plan.argv[0] == str(agent.store.get(H).python)  # type: ignore[union-attr]
    agent.attach(plan.record.id, 999999)


def test_offline_run_uses_the_cached_context(agent, fake_org, tmp_path):
    fake_org.add_context("e", H)
    agent.prepare_run(fake_org.url, "e", "python", ["python"])  # online: cached
    cached = json.loads(agent.contexts_file.read_text())
    assert len(cached) == 1 and next(iter(cached.values()))["answer"]["lock_hash"] == H
    fake_org.stop()
    out = tmp_path / "env.json"
    progress = []
    record, note = agent.run(
        fake_org.url, "e", "python", [sys.executable, "-c", DUMP, str(out)], progress=progress.append
    )
    assert note.startswith("offline: using the environment resolved on 20")
    assert note in progress
    assert record.popen is not None and record.popen.wait(30) == 0
    assert json.loads(out.read_text())["TGZR_LOCK_HASH"] == H


def test_offline_without_a_cached_answer_refuses(agent, fake_org):
    fake_org.stop()
    with pytest.raises(Offline, match="never resolved on this computer"):
        agent.prepare_run(fake_org.url, "e", "python", ["python"])


def test_a_spec_that_does_not_resolve_says_why(agent, fake_org):
    """The org answers no lock and uv's message (a DCC's bundled packages pinned to versions
    the index lacks): the agent said "not a lock hash: 'None'"."""
    from tgzr.edge.agent.org_api import OrgRefused

    uv = "No solution found when resolving dependencies:\n  Because there is no version of packaging==25.0..."
    fake_org.contexts["shot"] = {"spec_hash": "s", "lock_hash": None, "error": uv, "profile": "python"}
    with pytest.raises(OrgRefused, match=r"(?s)do not resolve:.*packaging==25.0"):
        agent.prepare_run(fake_org.url, "shot", "python", ["python"])
    fake_org.contexts["shot"] = {"spec_hash": "s", "lock_hash": None, "error": None, "profile": "python"}
    with pytest.raises(OrgRefused, match="not resolved in time"):
        agent.prepare_run(fake_org.url, "shot", "python", ["python"])


def test_dcc_runs_build_a_target_folder(agent, fake_org, builder, tmp_path):
    fake_org.add_context("shot", H)
    dcc = {"python": str(tmp_path / "dcc" / "python.exe"), "python_version": "3.11", "version": "5.3.0"}
    plan = agent.prepare_run(fake_org.url, "shot", "dcc:blender", ["dcc"], dcc=dcc)
    info = agent.store.get(H)
    assert info is not None and info.kind == "target" and info.interpreter == dcc["python"]
    assert plan.env["PYTHONPATH"].split(";" if sys.platform == "win32" else ":")[0] == str(info.env_path)
    params = fake_org.queries[0]["params"]
    assert params["target"]["python_version"] == "3.11" and params["dcc_version"] == "5.3.0"
