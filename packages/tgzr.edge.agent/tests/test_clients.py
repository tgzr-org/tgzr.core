"""The org client manager: start/ready handshake, fallback, crashes, warm
budget (V3-D35), badges, Host requests, UI locks and the /clients API."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient
from tgzr.edge.agent import BuildRequest, ClientStartFailed
from tgzr.edge.agent.api import create_app
from tgzr.edge.agent.broker import NotSignedIn
from tgzr.edge.agent.clients import ClientSettings, NoDesktop, _default_resolver, lock_pins
from tgzr.edge.agent.org_api import OrgApi, OrgUnreachable
from tgzr.libs.localserver import LocalAccessGuard, Principal

LOCK = "iniconfig==2.0.0 --hash=sha256:00\n"
ORG = "https://a.example"
ORG_B = "https://b.example"
ORG_C = "https://c.example"


def h(n: int) -> str:
    return f"{n:02d}" + "c" * 62


class FakeProc:
    """A client process: reports ready (or fails) from a thread, like nice_client."""

    def __init__(self, behaviour: str, on_ready) -> None:
        self.pid = 4000 + id(self) % 1000
        self.code: int | None = None
        self.behaviour = behaviour
        if behaviour == "ready":
            threading.Timer(0.05, on_ready, args=(self,)).start()
        elif behaviour == "exit":
            self.code = 3

    def poll(self):
        return self.code

    def wait(self, timeout=None):
        self.code = 0 if self.code is None else self.code
        return self.code

    def terminate(self):
        self.code = -15

    def kill(self):
        self.code = -9


class Spawner:
    def __init__(self, agent) -> None:
        self.agent = agent
        self.plan: list[str] = []  # behaviour per spawn; default "ready"
        self.calls: list[dict] = []
        self.procs: list[FakeProc] = []

    def __call__(self, argv, env, **kw):
        self.calls.append({"argv": argv, "env": env, **kw})
        principal = self.agent.secrets.check(env["TGZR_AGENT_SECRET"])
        port = 50000 + len(self.calls)

        def ready(proc):
            self.agent.clients.ready(principal, port, proc.pid)

        proc = FakeProc(self.plan.pop(0) if self.plan else "ready", ready)
        self.procs.append(proc)
        return proc


def link_transport(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/_tgzr/launch-link":
        return httpx.Response(
            200, json={"url": f"{request.url.scheme}://{request.url.host}:{request.url.port}/?launch=x"}
        )
    return httpx.Response(200, json={})


@pytest.fixture
def manager(agent, monkeypatch):
    m = agent.clients
    m.popen = Spawner(agent)
    m.http = httpx.Client(transport=httpx.MockTransport(link_transport))
    m.start_timeout = 2
    mem = {}
    m.memory = lambda pid: mem.get(pid, 100.0)
    m.mem = mem  # type: ignore[attr-defined]
    monkeypatch.setattr(agent.org_api, "edge_requirements", lambda org, params: {"lock_hash": None, "conflicts": []})
    for org, n in ((ORG, 1), (ORG_B, 2), (ORG_C, 3)):
        agent.ui.set_current(org, BuildRequest(h(n), LOCK))
    return m


def test_start_handshake_env_and_launch_link(manager, agent):
    c = manager.start(ORG)
    assert c.state == "running" and c.port == 50001 and c.lock_hash == h(1)
    call = manager.popen.calls[0]
    assert call["argv"][1:] == ["-m", "tgzr.edge.nice_client", "--window", "none"]
    env = call["env"]
    assert env["TGZR_ORG"] == ORG and env["TGZR_HOME"] == str(agent.home) and env["TGZR_DESKTOP"] == "1"
    assert env["TGZR_AGENT_URL"] == agent.url and env["TGZR_LOCK_HASH"] == h(1)
    assert agent.secrets.check(env["TGZR_AGENT_SECRET"]).attrs["client"] == "1"
    assert env["TGZR_CLIENT_LINK_SECRET"] != env["TGZR_AGENT_SECRET"]
    assert manager.launch_url(ORG) == "http://127.0.0.1:50001/?launch=x"
    # single instance: a second start answers the running one
    assert manager.start(ORG) is c and len(manager.popen.calls) == 1


def test_web_mode_spawns_browser_window_with_reload(manager):
    c = manager.start(ORG, window="browser", reload=True)
    assert c.row()["reload"] is True
    call = manager.popen.calls[0]
    assert call["argv"][-3:] == ["--window", "browser", "--reload"]
    assert "TGZR_DESKTOP" not in call["env"]


def test_a_crash_at_start_falls_back_once_to_the_previous_env(manager, agent):
    agent.ui.set_current(ORG, BuildRequest(h(9), LOCK))  # new current; previous = h(1)
    manager.popen.plan = ["exit", "ready"]
    c = manager.start(ORG)
    assert c.fell_back and c.lock_hash == h(1) and "previous" in c.message
    assert h(9) in agent.ui.chain(ORG).failing
    assert manager.popen.calls[0]["env"]["TGZR_LOCK_HASH"] == h(9)


def test_reported_failure_and_no_previous_env(manager, agent):
    def failing(argv, env, **kw):
        principal = agent.secrets.check(env["TGZR_AGENT_SECRET"])
        proc = FakeProc("silent", None)
        threading.Timer(0.05, agent.clients.failed, args=(principal, "bad plugin")).start()
        return proc

    manager.popen = failing
    with pytest.raises(ClientStartFailed, match="bad plugin"):
        manager.start(ORG)
    assert manager.client(ORG).state == "failed"


def test_not_ready_in_time(manager):
    manager.popen.plan = ["silent"]
    manager.start_timeout = 0.3
    agent_ui = manager.agent.ui
    with pytest.raises(ClientStartFailed, match="not ready within"):
        manager.start(ORG)
    assert h(1) in agent_ui.chain(ORG).failing


def test_crash_after_ready_is_reported_not_fallen_back(manager):
    c = manager.start(ORG)
    c.popen.code = 1
    manager.poll()
    assert c.state == "crashed" and "unexpectedly" in c.message and c.secret == ""


def test_ready_needs_a_client_principal(manager):
    with pytest.raises(PermissionError):
        manager.ready(Principal("process", attrs={"org": ORG}), 1)


def test_warm_clients_count_and_idle(manager):
    now = [1000.0]
    manager.clock = lambda: now[0]
    manager.set_settings({"warm_clients": 1, "idle_minutes": 20, "warm_memory_mb": 10_000})
    for org in (ORG, ORG_B, ORG_C):
        manager.start(org)
        manager.set_shown(org, True)
        now[0] += 10
        manager.set_shown(org, False)
    states = {o: manager.client(o).state for o in (ORG, ORG_B, ORG_C)}
    assert states == {ORG: "stopped", ORG_B: "stopped", ORG_C: "running"}
    assert "warm clients" in manager.client(ORG).message
    manager.set_shown(ORG_C, True)
    now[0] += 3600
    assert manager.enforce_budget() == []  # shown: never stopped
    manager.set_shown(ORG_C, False)
    now[0] += 21 * 60
    assert manager.enforce_budget() == [ORG_C]
    assert "idle" in manager.client(ORG_C).message


def test_memory_budget_stops_least_recently_used_hidden(manager, agent):
    now = [0.0]
    manager.clock = lambda: now[0]
    manager.set_settings({"warm_clients": 5, "warm_memory_mb": 450})
    for org in (ORG, ORG_B, ORG_C):
        c = manager.start(org)
        manager.mem[c.pid] = 200.0
        now[0] += 1
        manager.set_shown(org, False)
    manager.poll()
    assert manager.enforce_budget() == [ORG]  # 600 > 450: the oldest goes
    assert manager.client(ORG_B).state == manager.client(ORG_C).state == "running"


def test_settings_validation():
    s = ClientSettings.from_json({"warm_clients": "2"})
    assert s.warm_clients == 2 and s.warm_memory_mb == 1024
    with pytest.raises(ValueError):
        ClientSettings.from_json({"idle_minutes": -1})


def test_badges_from_events_and_host(manager, agent, monkeypatch):
    counts = iter([2, 5, 5, 5])
    monkeypatch.setattr(agent.org_api, "attention", lambda org: next(counts))
    fire = threading.Event()

    def events(org):
        yield None
        fire.wait(2)
        yield None
        time.sleep(5)

    manager.watch_badges(ORG, events=events, debounce=0.05, retry=10)
    deadline = time.monotonic() + 3
    while manager.client(ORG).badge != 2 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert manager.client(ORG).badge == 2
    fire.set()
    while manager.client(ORG).badge != 5 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert manager.client(ORG).badge == 5
    c = manager.start(ORG)
    principal = agent.secrets.check(manager.popen.calls[-1]["env"]["TGZR_AGENT_SECRET"])
    manager.host_request(principal, "set_badge", {"count": 7})
    assert c.badge == 7
    manager.stop(ORG)
    assert c.badge == 5  # back to the org's attention count
    manager._stop.set()


def test_host_requests_go_to_the_desktop(manager, agent):
    c = manager.start(ORG)
    principal = agent.secrets.check(manager.popen.calls[-1]["env"]["TGZR_AGENT_SECRET"])
    with pytest.raises(NoDesktop):
        manager.host_request(principal, "notify", {"title": "hi"})
    q = manager.hub.subscribe()
    assert manager.host_request(principal, "notify", {"title": "hi"}) is None
    event, payload = q.get(timeout=1)
    assert event == "host" and payload["op"] == "notify" and payload["org"] == c.org

    def answer():
        while True:
            event, payload = q.get(timeout=2)
            if event == "host":
                manager.host.reply(payload["id"], ["C:/a.png"])
                return

    threading.Thread(target=answer).start()
    assert manager.host_request(principal, "pick_files", {}) == ["C:/a.png"]
    with pytest.raises(ValueError):
        manager.host_request(principal, "format_disk", {})


def test_ui_lock_from_edge_requirements_and_overlay(manager, agent, monkeypatch):
    org = "https://new.example"
    text = "# lock\nacme-plugin==1.4.0 \\\n    --hash=sha256:aa\ntgzr-edge-nice-client==3.0.0 --hash=sha256:bb\n"
    assert lock_pins(text) == ["acme-plugin==1.4.0", "tgzr-edge-nice-client==3.0.0"]
    seen = {}

    def resolver(reqs, target, **kw):
        seen.update(reqs=list(reqs), **kw)

        class Lock:
            lock_hash = h(42)
            text = "# overlay\n" + LOCK

        return Lock()

    manager.resolver = resolver
    monkeypatch.setattr(
        agent.org_api,
        "edge_requirements",
        lambda o, p: {"lock_hash": h(41), "lock_text": text, "indexes": ["https://pkgs.new.example/simple"]},
    )
    assert manager.refresh_ui_lock(org) == h(41)
    assert agent.ui.chain(org).current == h(41)
    manager.set_user_packages(org, ["my-tool>=1"])
    assert manager.refresh_ui_lock(org) == h(42)
    assert seen["reqs"] == ["acme-plugin==1.4.0", "tgzr-edge-nice-client==3.0.0", "my-tool>=1"]
    assert seen["constraints"] == ["acme-plugin==1.4.0", "tgzr-edge-nice-client==3.0.0"]
    assert seen["indexes"] == ["https://pkgs.new.example/simple"]  # the org's
    agent.ui._threads[org].join(5)
    chain = agent.ui.chain(org)
    assert chain.current == h(41) and chain.pending == h(42)  # offered, not forced


def test_dev_repo_uses_the_repository_interpreter(manager, tmp_path):
    with pytest.raises(ClientStartFailed, match="uv sync"):
        manager.start(ORG, dev_repo=str(tmp_path))
    py = tmp_path / ".venv" / "Scripts" / "python.exe"
    py = py if __import__("sys").platform == "win32" else tmp_path / ".venv" / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text("")
    c = manager.start(ORG, dev_repo=str(tmp_path))
    assert c.lock_hash == "dev" and manager.popen.calls[-1]["argv"][0] == str(py)


def test_clients_api(manager, agent):
    user = agent.secrets.add(Principal("user", name="tgzr"))
    app = LocalAccessGuard(create_app(agent), allowed_hosts={"testserver"}, secrets=agent.secrets)
    with TestClient(app) as http:
        auth = {"Authorization": f"Bearer {user}"}
        r = http.post("/clients/a.example/start", params={"org": ORG}, json={}, headers=auth)
        assert r.status_code == 200, r.text
        assert r.json()["launch_url"].endswith("?launch=x") and r.json()["state"] == "running"
        rows = {c["org"]: c for c in http.get("/clients", headers=auth).json()["clients"]}
        assert rows[ORG]["state"] == "running" and rows[ORG]["signed_in"] is False
        assert rows[ORG]["reload"] is False
        from tgzr.orgs.connect import Tokens

        agent.broker.store.save(ORG, Tokens(access_token="t", expires_at=9e12, refresh_token="r"))
        agent.broker.signed_in_ttl = 0  # saved behind the broker's back: no cached answer
        rows = {c["org"]: c for c in http.get("/clients", headers=auth).json()["clients"]}
        assert rows[ORG]["signed_in"] is True
        assert http.post("/clients/settings", json={"warm_clients": 2}, headers=auth).json()["warm_clients"] == 2
        assert http.post("/clients/a.example/shown", params={"org": ORG}, json={"shown": True}, headers=auth).json()[
            "shown"
        ]
        assert http.post("/desktop/open", json={"link": "tgzr://a.example/x"}, headers=auth).status_code == 409
        client_secret = manager.popen.calls[0]["env"]["TGZR_AGENT_SECRET"]
        csec = {"Authorization": f"Bearer {client_secret}"}
        assert http.post("/clients/a.example/link", params={"org": ORG}, headers=csec).status_code == 403
        assert (
            http.post("/clients/host", json={"op": "set_badge", "args": {"count": 3}}, headers=csec).status_code == 200
        )
        assert http.post("/clients/host", json={"op": "notify", "args": {}}, headers=csec).status_code == 409
        assert http.post("/clients/a.example/stop", params={"org": ORG}, headers=auth).json()["state"] == "stopped"


@pytest.mark.parametrize("indexes", [[], ["https://index.example/simple"]])
def test_an_org_never_opened_here_needs_a_sign_in(manager, agent, monkeypatch, indexes):
    """No UI environment yet: the caller is told to sign the user in, whatever the index
    (the publisher policy needs the sign-in too)."""
    org = "https://fresh.example"

    def not_signed_in(_org, _params):
        raise NotSignedIn("not signed in")

    monkeypatch.setattr(agent.org_api, "edge_requirements", not_signed_in)
    manager.client_alone_indexes = indexes
    with pytest.raises(NotSignedIn):
        manager.start(org)
    assert manager.client(org).state == "failed"
    user = agent.secrets.add(Principal("user", name="tgzr"))
    app = LocalAccessGuard(create_app(agent), allowed_hosts={"testserver"}, secrets=agent.secrets)
    with TestClient(app) as http:
        auth = {"Authorization": f"Bearer {user}"}
        r = http.post("/clients/fresh.example/start", params={"org": org}, json={}, headers=auth)
    assert (r.status_code, r.json()["code"]) == (401, "not_signed_in")
    assert manager.start(ORG).state == "running"  # opened before: starts on its last environment


def test_an_org_never_opened_here_says_why_it_refuses(manager, agent, monkeypatch):
    org, reason = "https://fresh.example", "bob@x.example is not a member of this org: ask an org admin to invite them"

    def refused(request):
        problem = {"type": "https://tgzr.net/problems/membership_required", "status": 403, "detail": reason}
        return httpx.Response(403, json=problem)

    api = OrgApi(lambda _org: "token", http=httpx.Client(transport=httpx.MockTransport(refused)))
    monkeypatch.setattr(agent.org_api, "edge_requirements", api.edge_requirements)
    user = agent.secrets.add(Principal("user", name="tgzr"))
    app = LocalAccessGuard(create_app(agent), allowed_hosts={"testserver"}, secrets=agent.secrets)
    with TestClient(app) as http:
        auth = {"Authorization": f"Bearer {user}"}
        r = http.post("/clients/fresh.example/start", params={"org": org}, json={}, headers=auth)
    assert r.status_code == 502 and r.json()["code"] == "membership_required" and r.json()["detail"] == reason

    def unreachable(_org, _params):
        raise OrgUnreachable(f"{org} cannot be reached")

    monkeypatch.setattr(agent.org_api, "edge_requirements", unreachable)
    with pytest.raises(OrgUnreachable, match="cannot be reached"):
        manager.start(org)


def test_overlay_and_restart(manager, agent, monkeypatch):
    text = "acme==1.0 --hash=sha256:aa\n"
    answer = {"lock_hash": h(1), "lock_text": text, "indexes": ["https://pkgs.a.example/simple"]}
    monkeypatch.setattr(agent.org_api, "edge_requirements", lambda o, p: answer)

    class Lock:
        lock_hash = h(60)
        text = LOCK

    manager.resolver = lambda reqs, target, **kw: Lock()
    c = manager.start(ORG)
    manager.set_shown(ORG, True)
    assert manager.set_overlay(ORG, ["my-tool"]) == h(60)
    assert manager.user_packages(ORG) == ["my-tool"]
    agent.ui._threads[ORG].join(5)
    assert agent.ui.chain(ORG).pending == h(60)
    # The org's lock and what it means here, with the user's package: what the client compares.
    [row] = [r for r in manager.rows() if r["org"] == ORG]
    assert (row["ui_org_lock"], row["ui_target"]) == (h(1), h(60))
    first_port = c.port
    manager.restart_in_background(ORG).join(5)
    c = manager.client(ORG)
    assert c.state == "running" and c.lock_hash == h(60) and c.port != first_port and c.shown
    assert manager.set_overlay(ORG, []) == h(1)  # back to the org lock


def test_overlay_without_an_index_says_so(manager, agent, monkeypatch):
    text = "acme==1.0 --hash=sha256:aa\n"
    monkeypatch.setattr(agent.org_api, "edge_requirements", lambda o, p: {"lock_hash": h(1), "lock_text": text})
    manager.client_alone_indexes = []
    with pytest.raises(ValueError, match="left out: no package index to install them from"):
        manager.set_overlay(ORG, ["my-tool"])


def test_overlay_resolves_for_real_against_the_org_index(manager, agent, monkeypatch, tmp_path):
    """The real resolver (uv) with a local index: a missing index fails here."""
    import sys

    sys.path.insert(0, str(Path(__file__).parents[2] / "tgzr.libs.package_management" / "tests"))
    from pm_wheels import make_wheel

    simple = tmp_path / "simple"
    for name, version, requires in (("acme-plugin", "1.4.0", ()), ("my-tool", "1.0", ("acme-plugin",))):
        folder = simple / name
        folder.mkdir(parents=True)
        wheel = make_wheel(folder, name, version, requires)
        (folder / "index.html").write_text(f'<a href="{wheel.name}">{wheel.name}</a>')
    text = "acme-plugin==1.4.0 --hash=sha256:aa\n"
    answer = {"lock_hash": h(1), "lock_text": text, "indexes": [simple.as_uri()]}
    monkeypatch.setattr(agent.org_api, "edge_requirements", lambda o, p: answer)
    monkeypatch.setattr(agent.ui, "prefetch_in_background", lambda *a, **kw: None)  # no build
    manager.resolver = _default_resolver
    lock_hash = manager.set_overlay(ORG, ["my-tool"])
    assert lock_hash != h(1)


def test_overlay_refused_when_org_gives_no_lock(manager):
    with pytest.raises(ValueError, match="no UI lock|do not resolve"):
        manager.set_overlay(ORG, ["x"])


def test_client_processes_may_use_client_endpoints(manager, agent, monkeypatch):
    monkeypatch.setattr(agent.broker, "sign_in", lambda org: None)
    monkeypatch.setattr(agent.broker, "sign_out", lambda org: None)
    monkeypatch.setattr(manager, "set_overlay", lambda org, pkgs: h(61))
    restarted = []
    monkeypatch.setattr(manager, "restart_in_background", restarted.append)
    manager.start(ORG)
    csec = {"Authorization": f"Bearer {manager.popen.calls[0]['env']['TGZR_AGENT_SECRET']}"}
    tool = agent.secrets.add(Principal("process", name="run", attrs={"org": ORG}))
    tsec = {"Authorization": f"Bearer {tool}"}
    app = LocalAccessGuard(create_app(agent), allowed_hosts={"testserver"}, secrets=agent.secrets)
    with TestClient(app) as http:
        assert http.post("/signin", json={"org": ORG_B}, headers=csec).status_code == 200
        assert http.post("/signout", json={"org": ORG_B}, headers=csec).status_code == 200
        assert http.get("/clients", headers=csec).status_code == 200
        r = http.post("/clients/b.example/start", params={"org": ORG_B}, json={}, headers=csec)
        assert r.status_code == 200, r.text
        assert http.post("/clients/b.example/stop", params={"org": ORG_B}, headers=csec).status_code == 200
        r = http.post("/clients/overlay", json={"org": ORG, "packages": ["t"]}, headers=csec)
        assert r.json() == {"org": ORG, "lock_hash": h(61)}
        assert http.post("/clients/overlay", json={"org": ORG_B, "packages": []}, headers=csec).status_code == 403
        assert http.post("/clients/restart", json={"org": ORG}, headers=csec).status_code == 202
        assert http.post("/clients/restart", json={"org": ORG_B}, headers=csec).status_code == 403
        assert restarted == [ORG]
        for path, body in (("/signin", {"org": ORG}), ("/clients/restart", {"org": ORG})):
            assert http.post(path, json=body, headers=tsec).status_code == 403
        assert http.get("/clients", headers=tsec).status_code == 403
        assert http.post("/environments/x/pin", headers=csec).status_code == 403  # still user-only


def test_the_client_alone_comes_from_the_orgs_indexes_when_it_gives_no_lock(manager, agent, monkeypatch):
    """A signed-in org whose UI requirements do not resolve answers without a lock, and
    still names its indexes: the client alone is built from them, no TGZR_INDEX_URL needed."""
    org = "https://fresh.example"
    answer = {"lock_hash": None, "conflicts": [], "indexes": ["https://org-index.example/simple"]}
    monkeypatch.setattr(agent.org_api, "edge_requirements", lambda o, p: answer)
    seen = {}

    def resolver(reqs, target, **kw):
        seen.update(reqs=list(reqs), **kw)

        class Lock:
            lock_hash = h(51)
            text = LOCK

        return Lock()

    manager.resolver = resolver
    manager.client_alone_indexes = []
    c = manager.start(org)
    assert c.lock_hash == h(51) and seen["reqs"][0].startswith("tgzr.edge.nice_client==")
    assert seen["indexes"] == ["https://org-index.example/simple"]


def test_the_rows_say_which_ui_environments_failed_to_build(manager, agent):
    manager.start(ORG)
    agent.ui.build_failed(ORG, h(70), "no version of acme-tools==0.320")
    [row] = [r for r in manager.rows() if r["org"] == ORG]
    assert row["ui_failed"] == {h(70): "no version of acme-tools==0.320"}


# -- the agent's exit: every client at once, a forced stop kills ---------------------------


def _closing_events(q) -> list[dict]:
    out = []
    while not q.empty():
        event, payload = q.get_nowait()
        if event == "closing":
            out.append(payload)
    return out


def test_close_stops_every_client_at_once_and_says_so(manager):
    asked: list[str] = []

    def slow_shutdown(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/_tgzr/shutdown":
            asked.append(str(request.url.port))
            time.sleep(0.5)  # each client takes half a second to stop cleanly
            return httpx.Response(200, json={"ok": True})
        return link_transport(request)

    manager.http = httpx.Client(transport=httpx.MockTransport(slow_shutdown))
    manager.start(ORG)
    manager.start(ORG_B)
    q = manager.hub.subscribe()
    done = threading.Event()
    t0 = time.monotonic()
    manager.close(then=done.set)
    assert done.wait(3)
    assert time.monotonic() - t0 < 0.9  # at the same time, not one after the other
    assert len(asked) == 2 and [p.code for p in manager.popen.procs] == [0, 0]  # clean stops
    events = _closing_events(q)
    assert events[0]["orgs"] and {o["state"] for o in events[0]["orgs"]} == {"stopping"}
    last = events[-1]
    assert last["done"] and not last["forced"]
    assert {o["org"]: o["state"] for o in last["orgs"]} == {ORG: "stopped", ORG_B: "stopped"}
    assert manager.client(ORG).state == "stopped" and manager.client(ORG).message == "the agent stopped"
    manager.shutdown()  # already closed: returns at once


def test_a_forced_close_kills_the_clients_without_asking_them(manager):
    asked: list[str] = []

    def record(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return link_transport(request)

    manager.start(ORG)
    manager.start(ORG_B)
    manager.http = httpx.Client(transport=httpx.MockTransport(record))
    q = manager.hub.subscribe()
    manager.shutdown(force=True)
    assert "/_tgzr/shutdown" not in asked
    assert [p.code for p in manager.popen.procs] == [-9, -9]
    last = _closing_events(q)[-1]
    assert last["done"] and last["forced"]


def test_forcing_a_clean_close_kills_the_clients_still_stopping(manager):
    release = threading.Event()

    def stuck(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/_tgzr/shutdown":
            release.wait(5)  # a client that does not stop
            return httpx.Response(200, json={"ok": True})
        return link_transport(request)

    manager.start(ORG)
    manager.http = httpx.Client(transport=httpx.MockTransport(stuck))
    done = threading.Event()
    manager.close(then=done.set)
    time.sleep(0.1)
    manager.close(force=True, then=lambda: pytest.fail("then is the first call's"))
    assert manager.popen.procs[0].code == -9
    release.set()
    assert done.wait(3)
    assert manager.closing_payload()["forced"]


def test_clients_run_in_their_own_process_group(manager):
    import sys

    manager.start(ORG)
    kw = manager.popen.calls[-1]
    if sys.platform == "win32":  # pragma: no cover
        assert kw["creationflags"]
    else:
        assert kw["start_new_session"] is True


@pytest.mark.skipif(__import__("sys").platform == "win32", reason="process groups: POSIX here")
def test_a_forced_stop_kills_the_clients_whole_process_group(manager, tmp_path):
    """A real client with a child process (the reloader's): both are killed."""
    import os
    import subprocess
    import sys

    from tgzr.edge.agent.agent import _own_group
    from tgzr.edge.agent.clients import ManagedClient
    from tgzr.edge.home_manager import pid_alive

    child_pid = tmp_path / "child.pid"
    script = (
        "import subprocess, sys, time, pathlib;"
        "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']);"
        f"pathlib.Path({str(child_pid)!r}).write_text(str(c.pid));"
        "time.sleep(60)"
    )
    popen = subprocess.Popen([sys.executable, "-c", script], **_own_group())
    deadline = time.monotonic() + 10
    while not child_pid.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    child = int(child_pid.read_text())
    c = ManagedClient(ORG, popen=popen, pid=popen.pid, state="running")
    manager._force_kill(c)
    assert popen.poll() is not None
    deadline = time.monotonic() + 5
    while pid_alive(child) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not pid_alive(child)
    try:
        os.waitpid(child, os.WNOHANG)
    except ChildProcessError:
        pass


# -- what the publisher policy refused (V3-D26) --------------------------------------------

PLATFORM = "https://pi.example/tgzr/beta"
OWN = "https://pi.example/own/beta"


@pytest.fixture
def refused(manager, agent, monkeypatch):
    """ORG's update needs OWN, ORG_B manages the home and does not accept it: refused."""
    lock = f"# indexes: {PLATFORM} {OWN}\n{LOCK}"
    locks = {ORG: h(80), ORG_B: h(2), ORG_C: h(3)}
    monkeypatch.setattr(
        agent.org_api,
        "edge_requirements",
        lambda o, p: {"lock_hash": locks[o], "lock_text": lock, "indexes": [PLATFORM, OWN]},
    )
    agent.publisher_policy.fetch = lambda org: {"org": "Miyu", "accepted": {"platform": PLATFORM}}
    agent.managing.set(ORG_B)
    for org in (ORG, ORG_B, ORG_C):
        manager.client(org)
    manager.refresh_ui_lock(ORG)
    agent.ui._threads[ORG].join(5)
    assert "Miyu does not accept" in _row(manager)["ui_failed"][h(80)]
    return manager


def _row(manager, org=ORG) -> dict:
    return next(r for r in manager.rows() if r["org"] == org)


def _settled(manager, agent, thread) -> dict:
    assert thread is not None
    thread.join(5)
    agent.ui._threads[ORG].join(5)
    return _row(manager)


def test_a_change_of_managing_org_tries_again_what_was_refused(refused, agent):
    """andarta, 2026-12-30: "Miyu does not accept" was still shown, and nothing tried again for
    15 minutes, after the managing org was set to none with every index approved."""
    agent.publisher_policy.approve(PLATFORM)
    agent.publisher_policy.approve(OWN)
    agent.managing.set(None)
    row = _settled(refused, agent, refused.policy_changed())
    assert row["ui_failed"] == {} and row["pending"] == h(80)
    assert refused.policy_changed() is None  # nothing refused any more: nothing to do


def test_without_a_managing_org_the_row_says_what_to_approve(refused, agent):
    assert _row(refused)["ui_approvals"] == {}  # Miyu decides: nothing for the user to approve
    agent.publisher_policy.approve(PLATFORM)
    agent.managing.set(None)
    row = _settled(refused, agent, refused.policy_changed())
    assert [i["url"] for i in row["ui_approvals"][h(80)]] == [OWN] and row["pending"] is None
    assert "you have not approved" in row["ui_failed"][h(80)]


def test_saving_packages_tries_again_at_once(manager, agent, builder, monkeypatch):
    """A failed build waits before the automatic checks try it again, never when the user asks."""
    monkeypatch.setattr(
        agent.org_api, "edge_requirements", lambda o, p: {"lock_hash": h(81), "lock_text": LOCK, "indexes": []}
    )
    builder.fail = "error: the network is down"
    manager.client(ORG)
    manager.refresh_ui_lock(ORG)
    agent.ui._threads[ORG].join(5)
    assert h(81) in _row(manager)["ui_failed"]
    builder.fail = None
    manager.refresh_ui_lock(ORG)  # automatic: not yet
    agent.ui._threads[ORG].join(5)
    assert h(81) in _row(manager)["ui_failed"] and _row(manager)["pending"] is None
    manager.set_overlay(ORG, [])
    agent.ui._threads[ORG].join(5)
    assert _row(manager)["ui_failed"] == {} and _row(manager)["pending"] == h(81)


def test_an_old_failure_is_not_shown_once_another_environment_is_wanted(refused, agent):
    agent.ui.set_target(ORG, h(90), h(90))
    assert _row(refused)["ui_failed"] == {}


def test_a_client_asks_and_the_desktop_approves(refused, agent):
    """The client cannot approve, nor choose what is asked: the agent asks the desktop about the
    indexes it recorded, and approves those once the user says yes there."""
    agent.publisher_policy.approve(PLATFORM)
    agent.managing.set(None)
    _settled(refused, agent, refused.policy_changed())
    refused.start(ORG)
    client = {"Authorization": f"Bearer {refused.popen.calls[-1]['env']['TGZR_AGENT_SECRET']}"}
    events = refused.hub.subscribe()
    asked: list[dict] = []
    answers = [False, True]

    def desktop() -> None:
        while answers:
            event, payload = events.get(timeout=5)
            if event == "host":
                asked.append(payload)
                refused.host.reply(payload["id"], answers.pop(0))

    thread = threading.Thread(target=desktop)
    thread.start()
    app = LocalAccessGuard(create_app(agent), allowed_hosts={"testserver"}, secrets=agent.secrets)
    with TestClient(app) as http:
        assert http.post("/policy/approve", json={"url": OWN}, headers=client).status_code == 403
        forged = {"op": "approve_indexes", "args": {"indexes": [{"name": "x", "url": "https://evil.example"}]}}
        assert http.post("/clients/host", json=forged, headers=client).status_code == 400
        assert http.post("/policy/ask-approval", json={"org": ORG_B}, headers=client).status_code == 403
        body = {"org": ORG, "indexes": [{"name": "x", "url": "https://evil.example"}]}
        r = http.post("/policy/ask-approval", json=body, headers=client)
        assert r.json() == {"approved": False, "lock_hash": None}
        assert OWN not in agent.publisher_policy.approvals()
        r = http.post("/policy/ask-approval", json=body, headers=client)
        assert r.json() == {"approved": True, "lock_hash": h(80)}
        thread.join(5)
        assert [[i["url"] for i in a["args"]["indexes"]] for a in asked] == [[OWN], [OWN]]
        assert set(agent.publisher_policy.approvals()) == {PLATFORM, OWN}
        agent.ui._threads[ORG].join(5)
        assert _row(refused)["pending"] == h(80)
        # Nothing waits any more.
        assert http.post("/policy/ask-approval", json=body, headers=client).status_code == 400


def test_asking_for_an_approval_needs_a_desktop(refused, agent):
    agent.managing.set(None)
    _settled(refused, agent, refused.policy_changed())
    with pytest.raises(NoDesktop):
        refused.ask_approval(ORG)
