"""Background runs with an entry point (V3-D52): records, logs, results, waiting, restarts."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest
from agent_fakes import FakeBuilder
from tgzr.edge.agent import Agent, TokenBroker
from tgzr.orgs.connect import MemoryTokenStore, Tokens

H = "b" * 64
HERE = Path(__file__).parent

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the fake venv's interpreter is a shell script")


def _python(agent: Agent, fake_org, entity: str = "e") -> None:
    """The fake build has no interpreter: one that runs this Python."""
    fake_org.add_context(entity, H)
    agent.ensure_context(fake_org.url, entity, "python")
    python = agent.store.get(H).python  # type: ignore[union-attr]
    assert python is not None
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    python.chmod(0o755)


ENV = {"PYTHONPATH": os.pathsep.join([str(HERE), os.environ.get("PYTHONPATH", "")])}


def _wait(agent: Agent, run_id: str, timeout: float = 30) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        record = agent.process(run_id)
        if record.ended_at is not None:
            return record.to_json()
        time.sleep(0.1)
    raise AssertionError(f"run {run_id} did not end")


def test_an_entry_run_records_its_output_result_and_exit_code(agent, fake_org):
    _python(agent, fake_org)
    record, _ = agent.run(fake_org.url, "e", "python", ["x", "y"], entry="agent_entries:report", env=ENV)
    assert record.argv[1:5] == ["-m", "tgzr.orgs.connect.entry", "--entry", "agent_entries:report"]
    done = _wait(agent, record.id)
    assert done["exit_code"] == 0 and done["entry"] == "agent_entries:report"
    assert json.loads(Path(done["result"]).read_text()) == {"lock_hash": H, "argv": ["x", "y"], "entity": "e"}
    assert f"working on {H}" in Path(done["output"]).read_text()


def test_a_failing_entry_ends_with_code_1_and_its_traceback_in_the_output(agent, fake_org):
    _python(agent, fake_org)
    record, _ = agent.run(fake_org.url, "e", "python", [], entry="agent_entries:boom", env=ENV)
    done = _wait(agent, record.id)
    assert done["exit_code"] == 1
    assert "RuntimeError: the render failed" in Path(done["output"]).read_text()


def test_the_exit_code_survives_an_agent_restart_during_the_run(agent, fake_org, tmp_path):
    _python(agent, fake_org)
    record, _ = agent.run(fake_org.url, "e", "python", [], entry="agent_entries:slow", env=ENV)
    # another agent on the same home (the first one restarted): it never spawned the run
    store = MemoryTokenStore()
    store.save(fake_org.url, Tokens(access_token="tok", expires_at=9e12, refresh_token="r"))
    other = Agent(
        tmp_path / "home",
        broker=TokenBroker(tmp_path / "home" / "agent" / "locks", store=store),
        builder=FakeBuilder(),
        url="http://127.0.0.1:2",
    )
    assert other.process(record.id).ended_at is None
    done = _wait(other, record.id)
    assert done["exit_code"] == 7 and done["ended_at"]  # written by the entry runner, not by an agent


def test_unknown_runs_and_bad_entries_are_refused(agent, fake_org):
    with pytest.raises(KeyError):
        agent.process("0123456789abcdef")  # well formed, unknown
    with pytest.raises(KeyError):
        agent.process("../escape")
    fake_org.add_context("e", H)
    with pytest.raises(ValueError, match="expected 'package.module:function'"):
        agent.prepare_run(fake_org.url, "e", "python", [], entry="not an entry")


def test_a_dcc_entry_is_passed_to_the_dcc_with_background(agent, fake_org, tmp_path):
    from dcc_fakes import FakeDescriptor

    exe = tmp_path / "fakedcc-5.3" / "fakedcc.exe"
    exe.parent.mkdir()
    exe.write_text("")
    desc = FakeDescriptor({exe: "5.3.0"})
    agent.dcc_descriptors = {"fakedcc": desc}
    fake_org.add_context("sh010", H, interpreter="~=5.3.0")
    plan = agent.prepare_run(fake_org.url, "sh010", "dcc:fakedcc", [], background=True, entry="studio.batch:run")
    assert desc.background is True
    assert plan.env["TGZR_DCC_ENTRY"] == "studio.batch:run"
    assert plan.env["TGZR_RUN_RESULT"].endswith("result.json") and plan.env["TGZR_RUN_STATUS"].endswith("status.json")
    agent.attach(plan.record.id, exit_code=0)
    assert agent.process(plan.record.id).exit_code == 0


def test_the_gc_removes_old_run_folders_and_trims_long_logs(agent, tmp_path):
    from tgzr.edge.agent.gc import collect_runs

    old = agent.runs_dir / "old"
    old.mkdir(parents=True)
    (old / "record.json").write_text("{}")
    os.utime(old / "record.json", (time.time() - 40 * 86400,) * 2)
    young = agent.runs_dir / "young"
    young.mkdir()
    (young / "output.log").write_bytes(b"a" * 3 * 1024**2 + b"THE END")
    running = agent.runs_dir / "running"
    running.mkdir()
    (running / "output.log").write_bytes(b"b" * 3 * 1024**2)
    os.utime(running / "output.log", (time.time() - 40 * 86400,) * 2)
    assert collect_runs(agent.runs_dir, running={"running"}, log_max_mb=1) == ["old"]
    log = (young / "output.log").read_bytes()
    assert log.startswith(b"[tgzr: the start of this log was removed") and log.endswith(b"THE END")
    assert len(log) < 1.1 * 1024**2 and (running / "output.log").stat().st_size == 3 * 1024**2


def test_the_api_runs_an_entry_and_long_polls_its_end(agent, fake_org):
    from starlette.testclient import TestClient
    from tgzr.edge.agent import AgentClient
    from tgzr.edge.agent.server import build_server

    _python(agent, fake_org)
    server, _ = build_server(agent.home, agent=agent, port=45998, secret="user-secret")
    http = TestClient(server.config.app, base_url="http://127.0.0.1:45998")
    client = AgentClient("http://127.0.0.1:45998", "user-secret", http=http)
    started = client.run(
        {
            "org": fake_org.url,
            "entity_id": "e",
            "profile": "python",
            "argv": [],
            "entry": "agent_entries:slow",
            "env": {**ENV, "AGENT_ENTRY_SLEEP": "0.5"},
        }
    )
    assert started["exit_code"] is None and started["entry"] == "agent_entries:slow"
    done = client.process(started["id"], wait=20)
    assert done["exit_code"] == 7 and done["ended_at"] and done["alive"] is False
    assert http.get("/processes/nope", headers={"authorization": "Bearer user-secret"}).status_code == 404


def test_tgzr_run_entry_returns_the_entrys_code_and_records_it(agent, fake_org, monkeypatch, tmp_path, capsys):
    from starlette.testclient import TestClient
    from tgzr.edge.agent import AgentClient, cli
    from tgzr.edge.agent.server import build_server

    _python(agent, fake_org)
    server, _ = build_server(agent.home, agent=agent, port=45997, secret="user-secret")
    client = AgentClient(
        "http://127.0.0.1:45997", "user-secret", http=TestClient(server.config.app, base_url="http://127.0.0.1:45997")
    )
    monkeypatch.setattr(cli, "_client", lambda home: client)
    monkeypatch.setenv("PYTHONPATH", ENV["PYTHONPATH"])
    monkeypatch.setenv("AGENT_ENTRY_SLEEP", "0")
    home = ["--home-dir", str(tmp_path / "home")]
    args = ["run", "--org", fake_org.url, "--context", "e", "--entry", "agent_entries:slow"]
    assert cli.main([*home, *args]) == 7
    [run_dir] = [p for p in agent.runs_dir.iterdir() if (p / "status.json").exists()]
    assert agent.process(run_dir.name).exit_code == 7
