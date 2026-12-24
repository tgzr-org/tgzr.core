"""Run records (V3-D52): their folders survive an agent restart, unknown runs are refused,
and the GC trims them."""

from __future__ import annotations

import os
import sys
import time

import pytest
from agent_fakes import FakeBuilder
from tgzr.edge.agent import Agent, TokenBroker
from tgzr.orgs.connect import MemoryTokenStore, Tokens


def test_a_run_record_survives_an_agent_restart(agent, fake_org, tmp_path):
    record = agent.spawn_command(fake_org.url, "e", [sys.executable, "-c", "import time; time.sleep(1)"])
    # another agent on the same home (the first one restarted): it never spawned the run
    store = MemoryTokenStore()
    store.save(fake_org.url, Tokens(access_token="tok", expires_at=9e12, refresh_token="r"))
    other = Agent(
        tmp_path / "home",
        broker=TokenBroker(tmp_path / "home" / "agent" / "locks", store=store),
        builder=FakeBuilder(),
        url="http://127.0.0.1:2",
    )
    seen = other.process(record.id)
    assert seen.ended_at is None and seen.entity_id == "e" and seen.argv[0] == sys.executable
    deadline = time.monotonic() + 30
    while other.process(record.id).ended_at is None:
        assert time.monotonic() < deadline, "the run did not end"
        time.sleep(0.1)
    agent.wait_all()


def test_unknown_runs_and_bad_entries_are_refused(agent, fake_org):
    with pytest.raises(KeyError):
        agent.process("0123456789abcdef")  # well formed, unknown
    with pytest.raises(KeyError):
        agent.process("../escape")
    fake_org.add_context("e", H)
    with pytest.raises(ValueError, match="expected 'package.module:function'"):
        agent.prepare_run(fake_org.url, "e", "python", [], entry="not an entry")


def test_a_dcc_entry_is_passed_to_the_dcc_with_background(agent, fake_org, tmp_path):
    from dcc_fakes import FakeLauncher, use_launchers

    exe = tmp_path / "fakedcc-5.3" / "fakedcc.exe"
    exe.parent.mkdir()
    exe.write_text("")
    desc = FakeLauncher({exe: "5.3.0"})
    use_launchers(agent, {"fakedcc": desc})
    fake_org.add_context("sh010", H, interpreter="~=5.3.0")
    plan = agent.prepare_run(fake_org.url, "sh010", "dcc:fakedcc", [], background=True, entry="studio.batch:run")
    assert "--background" in plan.argv  # the recipe's background command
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


H_JOB = "d" * 64  # the lock a job was submitted with; the context has moved on to H since


def test_a_run_by_lock_hash_uses_that_environment_not_the_contexts(agent, fake_org, builder):
    _python(agent, fake_org)  # the context's current lock: H
    fake_org.locks[H_JOB] = "# target: 3.12.9 x86_64-unknown-linux-gnu\niniconfig==2.0.0 --hash=sha256:00\n"
    plan = agent.prepare_run(fake_org.url, "e", "python", ["python", "-V"], lock_hash=H_JOB)
    assert plan.env["TGZR_LOCK_HASH"] == H_JOB and plan.record.lock_hash == H_JOB
    built = agent.store.get(H_JOB)
    assert built is not None and built.interpreter == "3.12"  # from the lock's header
    assert builder.builds[-1] == H_JOB
    agent.attach(plan.record.id, exit_code=0)


def test_tgzr_envs_ensure_builds_a_lock_hash(agent, fake_org, builder, monkeypatch, tmp_path, capsys):
    from starlette.testclient import TestClient
    from tgzr.edge.agent import AgentClient, cli
    from tgzr.edge.agent.server import build_server

    fake_org.locks[H_JOB] = "# target: 3.12.9 x86_64-unknown-linux-gnu\niniconfig==2.0.0 --hash=sha256:00\n"
    server, _ = build_server(agent.home, agent=agent, port=45996, secret="user-secret")
    client = AgentClient(
        "http://127.0.0.1:45996", "user-secret", http=TestClient(server.config.app, base_url="http://127.0.0.1:45996")
    )
    monkeypatch.setattr(cli, "_client", lambda home: client)
    home = ["--home-dir", str(tmp_path / "home")]
    assert cli.main([*home, "envs", "ensure", "--org", fake_org.url, "--lock", H_JOB]) == 0
    assert json.loads(capsys.readouterr().out)["hash"] == H_JOB and builder.builds == [H_JOB]


def test_a_farm_node_fetches_the_lock_with_the_job_token(agent, fake_org, builder, tmp_path):
    """No member signed in on a farm node: the job's token (V3-D33) fetches its lock, and a
    DCC install is chosen from the lock's header, without asking the org for a context."""
    from dcc_fakes import FakeLauncher, use_launchers

    exe = tmp_path / "fakedcc-5.3" / "fakedcc.exe"
    exe.parent.mkdir()
    exe.write_text("")
    use_launchers(agent, {"fakedcc": FakeLauncher({exe: "5.3.0"})})
    probe_python = f"{sys.version_info.major}.{sys.version_info.minor}"
    from tgzr.edge.agent.agent import host_target

    platform = host_target()["python_platform"]
    fake_org.locks[H_JOB] = f"# target: {probe_python}.0 {platform}\niniconfig==2.0.0 --hash=sha256:00\n"
    plan = agent.prepare_run(
        fake_org.url,
        "sh010",
        "dcc:fakedcc",
        [],
        background=True,
        entry="studio.render:run",
        lock_hash=H_JOB,
        job_token="job-token-1",
    )
    assert plan.env["TGZR_LOCK_HASH"] == H_JOB and plan.env["TGZR_DCC_ENTRY"] == "studio.render:run"
    assert fake_org.tokens_seen and set(fake_org.tokens_seen) == {"Bearer job-token-1"}  # no context query
    fake_org.locks["e" * 64] = f"# target: 2.7.0 {platform}\nx==1 --hash=sha256:00\n"
    with pytest.raises(LookupError, match="needs FakeDCC with Python 2.7"):
        agent.prepare_run(fake_org.url, "sh010", "dcc:fakedcc", [], lock_hash="e" * 64, job_token="job-token-1")
