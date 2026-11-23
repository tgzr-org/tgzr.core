"""Milestone 5: WebSocket subscriptions (spec: Realtime, Testing requirements)."""

from __future__ import annotations

import threading
import time

import pytest
from fastapi.testclient import TestClient
from org_conftest import bearer, member_token
from starlette.websockets import WebSocketDisconnect
from tgzr.orgs.org.api.app import create_app
from tgzr.orgs.org.auth import system_principal

ADMIN = system_principal("test")


def people(org, n, start=0):
    return [
        org.commands.execute(ADMIN, "directory.Person", "register", {"name": f"P{i}", "email": f"p{i}@x.io"}).position
        for i in range(start, start + n)
    ]


def collect(ws, until: int, max_messages: int = 1000) -> list[dict]:
    """Read until a checkpoint at or past ``until``; return event payloads."""
    events = []
    for _ in range(max_messages):
        msg = ws.receive_json()
        if msg["type"] == "event":
            events.append(msg["event"])
        elif msg["type"] == "checkpoint" and msg["position"] >= until:
            return events
        elif msg["type"] == "error":
            raise AssertionError(msg)
    raise AssertionError("no checkpoint reached")


def hello(ws, token, after=0, **filters):
    ws.send_json({"token": token, "after": after, **filters})
    ready = ws.receive_json()
    assert ready["type"] == "ready", ready
    return ready


def test_backlog_then_live_in_order(client, org, issuer):
    head = org.store.max_position()  # after the members' events
    backlog = people(org, 3)
    with client.websocket_connect("/subscribe") as ws:
        hello(ws, issuer.token(), after=head)
        got = collect(ws, backlog[-1])
        assert [e["position"] for e in got] == backlog
        live = people(org, 2, start=3)
        got2 = collect(ws, live[-1])
        assert [e["position"] for e in got2] == live
        assert got2[0]["data"]["name"] == "P3"


def test_resume_misses_nothing_and_duplicates_nothing(client, org, issuer):
    head = org.store.max_position()
    positions = people(org, 6)
    tok = issuer.token()
    seen: list[int] = []
    with client.websocket_connect("/subscribe") as ws:
        hello(ws, tok, after=head)
        while len(seen) < 3:  # disconnect mid-stream
            msg = ws.receive_json()
            if msg["type"] == "event":
                seen.append(msg["event"]["position"])
    more = people(org, 3, start=6)  # written while disconnected
    with client.websocket_connect("/subscribe") as ws:
        hello(ws, tok, after=seen[-1])
        seen += [e["position"] for e in collect(ws, more[-1])]
    assert seen == positions + more


def test_events_filtered_by_permission(client, org, issuer):
    pid = org.commands.execute(ADMIN, "directory.Person", "register", {"name": "A", "email": "a@x.io"}).aggregate_id
    org.catch_up()
    last = org.commands.execute(ADMIN, "tasks.Task", "create", {"title": "t", "assignee_id": pid}).position
    # Reader of tasks only: the role lacks directory:read.
    tok = member_token(org, issuer, "r", "tasks_reader")
    with client.websocket_connect("/subscribe") as ws:
        hello(ws, tok)
        got = collect(ws, last)
    assert {e["event_type"] for e in got} == {"tasks.Task.Created", "tasks.Task.Assigned"}


def test_filters(client, org, issuer):
    head = org.store.max_position()
    pos = people(org, 2)
    ids = [e.aggregate_id for e in org.store.read(after=head)]
    with client.websocket_connect("/subscribe") as ws:
        hello(ws, issuer.token(), aggregate_ids=[ids[1]])
        got = collect(ws, pos[-1])
    assert [e["aggregate_id"] for e in got] == [ids[1]]
    with client.websocket_connect("/subscribe") as ws:
        hello(ws, issuer.token(), event_types=["tasks.Task.Created"])
        assert collect(ws, pos[-1]) == []


@pytest.mark.parametrize(
    "token_kwargs",
    [dict(iss="https://evil.test"), dict(exp_in=-120), dict(aud="other")],
    ids=["wrong-issuer", "expired", "wrong-audience"],
)
def test_bad_tokens_are_refused(client, issuer, token_kwargs):
    with client.websocket_connect("/subscribe") as ws:
        ws.send_json({"token": issuer.token(**token_kwargs)})
        msg = ws.receive_json()
        assert msg["type"] == "error" and "unauthorized" in msg["detail"]
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4401


def test_token_via_header_and_expiry_closes_stream(client, org, issuer):
    org.settings.oidc_leeway_seconds = 0
    tok = issuer.token(exp_in=2)
    with client.websocket_connect("/subscribe", headers=bearer(tok)) as ws:
        ws.send_json({"after": 0})
        assert ws.receive_json()["type"] == "ready"
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            msg = ws.receive_json()
            if msg["type"] == "error":
                assert msg["detail"] == "token expired"
                break
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4401


def test_broadcaster_thread_stops_with_the_app(org, issuer):
    """Regression (CI segfault): the log-watching thread must be joined on
    shutdown, before the org closes the store it reads from."""
    with TestClient(create_app(org)) as c:
        with c.websocket_connect("/subscribe") as ws:
            hello(ws, issuer.token())
        assert any(t.name == "ws-broadcaster" and t.is_alive() for t in threading.enumerate())
    assert not any(t.name == "ws-broadcaster" and t.is_alive() for t in threading.enumerate())
