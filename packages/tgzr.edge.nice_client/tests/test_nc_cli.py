"""``python -m tgzr.edge.nice_client``: the agent's launch contract
(CLIENT_PROTOCOL.md), ``--check``, and the ready signal end to end."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
from nc_helpers import FakeAgent
from tgzr.edge.agent.client import AgentClient
from tgzr.edge.nice_client.agent import ClientAgent
from tgzr.edge.nice_client.cli import build_runtime, check, parse_args
from tgzr.edge.nice_client.plugins import CLIENT_API_VERSION

ENV = {
    "TGZR_ORG": "https://org.test/",
    "TGZR_HOME": "/home/tgzr",
    "TGZR_AGENT_URL": "http://127.0.0.1:1",
    "TGZR_AGENT_SECRET": "s",
    "TGZR_LOCK_HASH": "abc123",
    "TGZR_DESKTOP": "1",
}


def test_the_apps_files_are_the_person_s(monkeypatch):
    who: list[str | None] = ["a1b2"]
    monkeypatch.setenv("TGZR_HOME", ENV["TGZR_HOME"])
    monkeypatch.setattr(AgentClient, "person", lambda self, org: who[0])
    rt = build_runtime(parse_args(["--org", "https://org.test"]), ENV)
    assert rt.person == "a1b2" and rt.home is not None
    assert rt.apps_dir() == rt.home / "orgs" / "org.test" / "people" / "a1b2" / "apps"
    assert rt.computer_apps_dir() == rt.home / "orgs" / "org.test" / "apps"
    who[0] = None  # nobody is signed in: nothing is kept on the disk
    assert build_runtime(parse_args(["--org", "https://org.test"]), ENV).apps_dir() is None


def test_the_environment_contract(monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    args = parse_args([])
    assert args.window == "none" and args.org == "https://org.test/"
    rt = build_runtime(args, ENV)
    assert rt.org_url == "https://org.test" and rt.lock_hash == "abc123"
    assert rt.host_kind == "desktop" and rt.agent is not None and rt.session is not None
    assert rt.home is not None and rt.home.name == "tgzr"
    assert rt.person is None  # no agent answers here


def test_window_modes(monkeypatch):
    monkeypatch.delenv("TGZR_CLIENT_WINDOW", raising=False)
    env = {**ENV, "TGZR_DESKTOP": ""}
    assert build_runtime(parse_args(["--window", "browser", "--org", "https://o.test"]), env).host_kind == "browser"
    assert build_runtime(parse_args(["--no-ui", "--org", "https://o.test"]), env).host_kind == "headless"
    assert build_runtime(parse_args(["--org", "https://o.test"]), env).host_kind == "browser"  # no desktop attached


def test_without_the_agent_there_is_no_session():
    rt = build_runtime(parse_args(["--org", "https://o.test"]), {})
    assert rt.agent is None and rt.session is None


def test_check_report():
    report = check()
    assert report["client_api"] == CLIENT_API_VERSION
    assert report["builtin"] == ["apps", "manage"]
    names = [p["name"] for p in report["loaded"]]
    assert "example" in names  # the workspace installs the example apps


def test_ready_payload():
    agent = FakeAgent()
    ClientAgent(agent.client(), "https://org.test").ready(51234, "3.0.0", "3.0")
    [body] = agent.ops("/clients/ready")
    assert body["port"] == 51234 and body["client_api"] == "3.0" and body["pid"] == os.getpid()


@pytest.mark.slow
def test_the_client_process_reports_ready_and_serves_launch_links(tmp_path: Path):
    """The real process: ready on the agent API, a launch link through the guard, shutdown."""
    import uvicorn
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    received: list[dict] = []

    async def ready(request: Request) -> JSONResponse:
        assert request.headers["authorization"] == "Bearer proc-secret"
        received.append(await request.json())
        return JSONResponse({"ok": True})

    async def token(request: Request) -> JSONResponse:
        return JSONResponse({"error": "not signed in"}, status_code=401)

    server = uvicorn.Server(
        uvicorn.Config(
            Starlette(routes=[Route("/clients/ready", ready, methods=["POST"]), Route("/tokens/{org:path}", token)]),
            host="127.0.0.1",
            port=0,
            log_level="warning",
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    agent_port = server.servers[0].sockets[0].getsockname()[1]
    env = {
        **os.environ,
        "TGZR_ORG": "https://org.test",
        "TGZR_HOME": str(tmp_path),
        "TGZR_AGENT_URL": f"http://127.0.0.1:{agent_port}",
        "TGZR_AGENT_SECRET": "proc-secret",
        "TGZR_CLIENT_LINK_SECRET": "link-secret",
        "TGZR_LOCK_HASH": "dev",
    }
    log = (tmp_path / "client.log").open("wb")  # a file: a full pipe would block the client
    proc = subprocess.Popen(
        [sys.executable, "-m", "tgzr.edge.nice_client", "--window", "none"],
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + 60
        while not received and time.monotonic() < deadline and proc.poll() is None:
            time.sleep(0.1)
        assert received, (tmp_path / "client.log").read_text(errors="replace")
        port = received[0]["port"]
        assert received[0]["client_api"] == CLIENT_API_VERSION  # pid: the venv launcher on Windows runs a child python
        base = f"http://127.0.0.1:{port}"
        assert httpx.get(f"{base}/").status_code == 403  # no cookie, no launch token
        link = httpx.get(f"{base}/_tgzr/launch-link", headers={"Authorization": "Bearer link-secret"}).json()["url"]
        assert link.startswith(f"{base}/?launch=")
        with httpx.Client(follow_redirects=True) as browser:
            assert browser.get(link).status_code == 200
        r = httpx.post(f"{base}/_tgzr/shutdown", headers={"Authorization": "Bearer link-secret"})
        assert r.json() == {"ok": True}
        proc.wait(timeout=20)
    finally:
        if proc.poll() is None:
            proc.kill()
        server.should_exit = True
        log.close()
    assert json.dumps(received)
