"""Generic runs (V3-D61): spawned as given, listed per org, their output read by offset,
terminated with their process group."""

from __future__ import annotations

import sys
import time

import pytest
from starlette.testclient import TestClient
from tgzr.edge.agent import AgentClient, AgentError
from tgzr.edge.agent.server import build_server
from tgzr.libs.localserver import Principal

USER = "user-secret-for-tests"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups; Windows uses taskkill")


@pytest.fixture
def api(agent):
    server, _ = build_server(agent.home, agent=agent, port=45998, secret=USER)
    http = TestClient(server.config.app, base_url="http://127.0.0.1:45998")
    return AgentClient("http://127.0.0.1:45998", USER, http=http), http


def _wait_end(client: AgentClient, run_id: str, timeout: float = 20) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        record = client.process(run_id)
        if record["ended_at"]:
            return record
        time.sleep(0.1)
    raise AssertionError(f"run {run_id} did not end")


SCRIPT = (
    "import os, sys; print('org', os.environ['TGZR_ORG']); print('ctx', os.environ['TGZR_CONTEXT']); "
    "print('studio', os.environ.get('STUDIO')); print('path', os.environ.get('XPATH')); "
    "print('pythonpath', os.environ.get('PYTHONPATH')); print('secret', bool(os.environ['TGZR_AGENT_SECRET'])); "
    "print('home', os.environ['TGZR_HOME']); "
    "print('héllo ✓')"
)


def test_a_spawned_run_gets_its_env_ops_and_the_context(api, fake_org, agent, monkeypatch):
    client, _ = api
    monkeypatch.setenv("PYTHONPATH", "/from/the/agent")
    monkeypatch.setenv("XPATH", "/b")
    env_ops = [
        {"op": "set", "name": "STUDIO", "value": "acme"},
        {"op": "prepend_path", "name": "XPATH", "value": "/a"},
    ]
    record = client.spawn(
        {
            "org": fake_org.url,
            "entity_id": "SH010",
            "argv": [sys.executable, "-c", SCRIPT],
            "env_ops": env_ops,
            "label": {"app": "Python", "version": "3"},
        }
    )
    assert record["label"] == {"app": "Python", "version": "3"} and record["group"] is True
    done = _wait_end(client, record["id"])
    assert done["exit_code"] == 0
    text = client.output(record["id"])["text"]
    assert f"org {fake_org.url.rstrip('/')}" in text and "ctx SH010" in text and "studio acme" in text
    assert "path /a:/b" in text and "pythonpath None" in text and "secret True" in text
    assert "héllo ✓" in text
    assert f"home {agent.home}" in text  # V3-D63: scripts find this computer's app data


def test_a_spawned_run_records_its_entry_and_gets_a_result_file(api, fake_org):
    client, _ = api
    script = "import os, pathlib; pathlib.Path(os.environ['TGZR_RUN_RESULT']).write_text('{\"frames\": 24}')"
    record = client.spawn(
        {"org": fake_org.url, "entity_id": "SH010", "argv": [sys.executable, "-c", script], "entry": "acme.batch:run"}
    )
    assert record["entry"] == "acme.batch:run"
    done = _wait_end(client, record["id"])
    assert done["exit_code"] == 0 and done["entry"] == "acme.batch:run"
    assert open(done["result"], encoding="utf-8").read() == '{"frames": 24}'
    with pytest.raises(AgentError, match="expected 'package.module:function'"):
        client.spawn({"org": fake_org.url, "entity_id": "SH010", "argv": [sys.executable], "entry": "acme.batch"})


def test_output_is_read_by_offset_without_cutting_a_character(api, agent, fake_org):
    client, _ = api
    record = client.spawn({"org": fake_org.url, "entity_id": "e", "argv": [sys.executable, "-c", "print('aé' * 3)"]})
    _wait_end(client, record["id"])
    first = client.output(record["id"])
    assert first["text"].startswith("aéaéaé") and first["next"] == first["size"]
    assert client.output(record["id"], first["next"])["text"] == ""
    # a read ending inside "é" stops before it
    from tgzr.edge.agent.api import _whole_utf8

    assert _whole_utf8("aé".encode()[:2], 2) == (b"a", 1)


def test_terminate_ends_the_run_and_the_processes_it_started(api, fake_org, tmp_path):
    client, _ = api
    child_pid = tmp_path / "child.pid"
    script = (
        "import subprocess, sys, time, pathlib; "
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        f"pathlib.Path({str(child_pid)!r}).write_text(str(p.pid)); time.sleep(60)"
    )
    record = client.spawn({"org": fake_org.url, "entity_id": "e", "argv": [sys.executable, "-c", script]})
    deadline = time.monotonic() + 10
    while not child_pid.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    done = client.terminate(record["id"])
    assert done["terminated"] is True and done["alive"] is False and done["ended_at"]
    from tgzr.edge.home_manager import pid_alive

    pid = int(child_pid.read_text())
    deadline = time.monotonic() + 5
    while pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not pid_alive(pid)  # the grandchild went with its group


def test_runs_are_listed_per_org_and_clients_act_on_their_own_org_only(api, agent, fake_org):
    client, http = api
    mine = client.spawn({"org": fake_org.url, "entity_id": "e", "argv": [sys.executable, "-c", "pass"]})
    other = client.spawn({"org": "https://other.example", "entity_id": "e", "argv": [sys.executable, "-c", "pass"]})
    _wait_end(client, mine["id"])
    _wait_end(client, other["id"])
    assert [r["id"] for r in client.runs(fake_org.url)] == [mine["id"]]
    secret = agent.secrets.add(Principal("process", "c", {"org": fake_org.url, "client": "1"}))
    as_client = AgentClient("http://127.0.0.1:45998", secret, http=http)
    assert [r["id"] for r in as_client.runs("https://other.example")] == [mine["id"]]  # forced to its org
    assert as_client.output(mine["id"])["size"] >= 0
    with pytest.raises(AgentError) as e:
        as_client.terminate(other["id"])
    assert e.value.status == 403
    with pytest.raises(AgentError) as e:
        as_client.spawn({"org": "https://other.example", "entity_id": "e", "argv": ["true"]})
    assert e.value.status == 403
    dcc = agent.secrets.add(Principal("process", "d", {"org": fake_org.url}))  # a run, not a client
    with pytest.raises(AgentError) as e:
        AgentClient("http://127.0.0.1:45998", dcc, http=http).spawn(
            {"org": fake_org.url, "entity_id": "e", "argv": ["true"]}
        )
    assert e.value.status == 403


def test_a_command_that_cannot_start_is_an_error(api, fake_org):
    client, _ = api
    with pytest.raises(AgentError, match="cannot start /no/such/program") as e:
        client.spawn({"org": fake_org.url, "entity_id": "e", "argv": ["/no/such/program"]})
    assert e.value.status == 400
    with pytest.raises(AgentError, match="argv is empty"):
        client.spawn({"org": fake_org.url, "entity_id": "e", "argv": []})
    with pytest.raises(AgentError, match="needs a value"):
        client.spawn(
            {"org": fake_org.url, "entity_id": "e", "argv": ["true"], "env_ops": [{"op": "append_path", "name": "P"}]}
        )
