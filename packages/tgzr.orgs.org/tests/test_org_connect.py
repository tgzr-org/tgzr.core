"""tgzr.orgs.connect against a live org (the generated-SDK test is gone: V3-D10).

Milestone 7: the generated Python client SDK and the desktop helpers,
end to end against a live org (uvicorn) with the first-party modules."""

from __future__ import annotations

import base64
import hashlib
import socket
import threading
import time

import httpx
import pytest
import tgzr.orgs.org.api.ws as ws_mod
import uvicorn
from org_conftest import FakeProvider, RoutingTransport
from tgzr.orgs.connect import LoginError, MemoryTokenStore, OrgConnection, Tokens, pkce_pair
from tgzr.orgs.org.api.app import create_app
from tgzr.orgs.org.auth import system_principal


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def live_org(org):
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(org), host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    t.join(timeout=10)


@pytest.fixture
def provider(issuer):
    return FakeProvider(issuer)


def connection(live_org, provider, store=None):
    return OrgConnection(
        live_org,
        token_store=store or MemoryTokenStore(),
        http=httpx.Client(transport=RoutingTransport(provider), timeout=10),
    )


def test_pkce_pair_is_rfc7636_s256():
    v, c = pkce_pair()
    assert 43 <= len(v) <= 128
    assert c == base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()


def test_login_rejects_state_mismatch(live_org, provider):
    provider.tamper_state = True
    conn = connection(live_org, provider)
    with pytest.raises(LoginError, match="state mismatch"):
        conn.login(open_browser=provider.browser, timeout=10)
    assert conn.store.load(conn.org_url) is None


def test_expired_access_token_is_refreshed(live_org, provider):
    store = MemoryTokenStore()
    conn = connection(live_org, provider, store)
    t = conn.login(open_browser=provider.browser, timeout=10)
    store.save(conn.org_url, Tokens(access_token="stale", expires_at=time.time() - 1, refresh_token=t.refresh_token))
    fresh = conn.access_token()
    assert fresh != "stale"
    r = httpx.get(f"{conn.org_url}/queries/directory/people", headers={"Authorization": f"Bearer {fresh}"})
    assert [p["name"] for p in r.json()] == ["alice"]


def test_one_store_holds_several_orgs(live_org, provider):
    store = MemoryTokenStore()
    a = connection(live_org, provider, store)
    a.login(open_browser=provider.browser, timeout=10)
    other = "https://other-organization.example"
    store.save(other, Tokens(access_token="x", expires_at=time.time() + 60))
    assert set(store.data) == {a.org_url, other}


def test_subscribe_streams_backlog_then_live(live_org, provider, org):
    conn = connection(live_org, provider)
    conn.login(open_browser=provider.browser, timeout=10)
    admin = system_principal("t")
    for i in range(3):
        org.commands.execute(admin, "tasks.Task", "create", {"title": f"t{i}"})

    got: list[int] = []
    stop = threading.Event()

    def consume():
        for ev in conn.subscribe(stop=stop, reconnect_delay=0.1):
            got.append(ev["position"])

    th = threading.Thread(target=consume, daemon=True)
    th.start()
    deadline = time.monotonic() + 10
    while len(got) < org.store.max_position() and time.monotonic() < deadline:
        time.sleep(0.05)
    for i in range(3, 5):
        org.commands.execute(admin, "tasks.Task", "create", {"title": f"t{i}"})
    while len(got) < org.store.max_position() and time.monotonic() < deadline:
        time.sleep(0.05)
    stop.set()
    th.join(timeout=5)
    assert got == [e.position for e in org.store.read(after=0)]


def test_subscribe_from_now_skips_the_backlog(live_org, provider, org):
    conn = connection(live_org, provider)
    conn.login(open_browser=provider.browser, timeout=10)
    admin = system_principal("t")
    org.commands.execute(admin, "tasks.Task", "create", {"title": "before"})
    org.commands.execute(admin, "directory.Person", "register", {"name": "Ada", "email": "ada@example.com"})

    got: list[dict] = []
    stop = threading.Event()

    def consume():
        for ev in conn.subscribe(after=None, event_types=["tasks.Task.Created"], stop=stop, reconnect_delay=0.1):
            got.append(ev)

    th = threading.Thread(target=consume, daemon=True)
    th.start()
    time.sleep(1.0)  # let the subscription start at the head
    org.commands.execute(admin, "directory.Person", "register", {"name": "Bob", "email": "bob@example.com"})
    org.commands.execute(admin, "tasks.Task", "create", {"title": "after"})
    deadline = time.monotonic() + 10
    while not got and time.monotonic() < deadline:
        time.sleep(0.05)
    stop.set()
    th.join(timeout=5)
    assert [e["data"]["title"] for e in got] == ["after"]


def test_on_position_reports_head_and_filtered_checkpoints(live_org, provider, org):
    conn = connection(live_org, provider)
    conn.login(open_browser=provider.browser, timeout=10)
    admin = system_principal("t")
    head = org.commands.execute(admin, "tasks.Task", "create", {"title": "before"}).position
    positions: list[int] = []
    got: list[dict] = []
    stop = threading.Event()

    def consume():
        for ev in conn.subscribe(
            after=None,
            event_types=["tasks.Task.Completed"],
            stop=stop,
            reconnect_delay=0.1,
            on_position=positions.append,
        ):
            got.append(ev)

    th = threading.Thread(target=consume, daemon=True)
    th.start()
    deadline = time.monotonic() + 10
    while not positions and time.monotonic() < deadline:
        time.sleep(0.05)
    assert positions == [head]  # the head at start
    last = org.commands.execute(admin, "tasks.Task", "create", {"title": "filtered out"}).position
    while positions[-1] < last and time.monotonic() < deadline:
        time.sleep(0.05)
    stop.set()
    th.join(timeout=5)
    assert not got and positions[-1] == last


def test_scopes_come_from_the_org(live_org, provider, org):
    """The desktop client requests exactly the scopes the org publishes in
    /info, fixed since D52; there are no per-app scopes (D37)."""
    conn = connection(live_org, provider)
    assert conn.info()["auth"]["scopes"] == ["openid", "offline_access", "email", "profile"]
    tokens = conn.login(open_browser=provider.browser, timeout=10)
    assert tokens.scope == "openid offline_access email profile"


def test_api_token_connection_needs_no_sign_in(live_org, org, monkeypatch):
    """Headless use (D40): typed calls and subscriptions with an org API token;
    a revoked token stops the subscription with LoginError instead of looping."""
    monkeypatch.setattr(ws_mod, "TOKEN_RECHECK_EVERY", 0.0)
    tok, plaintext = org.tokens.create("proc", ["member"], created_by="test")
    # No issuer is reachable through this client: discovery would fail.
    conn = OrgConnection(live_org, api_token=plaintext, http=httpx.Client(timeout=5))
    auth = {"Authorization": f"Bearer {conn.access_token()}"}
    r = httpx.post(f"{live_org}/aggregates/tasks.Task/commands/create", json={"title": "from a reactor"}, headers=auth)
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["position"] >= 1
    rows = httpx.get(
        f"{live_org}/queries/tasks/board", params={"min_position": created["position"]}, headers=auth
    ).json()
    assert [row["title"] for row in rows] == ["from a reactor"]

    got: list[dict] = []
    errors: list[Exception] = []
    stop = threading.Event()

    def consume():
        try:
            for ev in conn.subscribe(stop=stop, reconnect_delay=0.1, event_types=["tasks.Task.Created"]):
                got.append(ev)
        except LoginError as e:
            errors.append(e)

    th = threading.Thread(target=consume, daemon=True)
    th.start()
    deadline = time.monotonic() + 10
    while not got and time.monotonic() < deadline:
        time.sleep(0.05)
    assert got[0]["actor"] == f"org|token:{tok.id}" and got[0]["app"] == "proc"
    org.tokens.revoke(tok.id)
    th.join(timeout=10)
    stop.set()
    assert errors and "unauthorized" in str(errors[0])
