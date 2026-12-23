"""``GET /events/stream``: SSE subscriptions (api.md "Subscriptions", V3-D11; M2 acceptance).

Run against a live org (uvicorn in a thread): the stream is infinite, so the
test client cannot buffer it.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field

import httpx
import pytest
import tgzr.orgs.org.api.stream as stream_mod
from org_conftest import add_member, bearer, grant, new_project, new_task, sync_access
from tgzr.orgs.org.auth import system_principal

ADMIN = system_principal("test")


@dataclass
class Frames:
    events: list[dict] = field(default_factory=list)
    ids: list[int] = field(default_factory=list)
    checkpoints: list[int] = field(default_factory=list)
    specials: list[str] = field(default_factory=list)
    status: int | None = None
    content_type: str = ""
    done: threading.Event = field(default_factory=threading.Event)


def read_stream(url: str, headers: dict, params: dict | None = None, until=None, timeout: float = 10) -> Frames:
    """Read SSE frames until ``until(frames)`` is true, the server ends, or ``timeout``."""
    out = Frames()

    def run() -> None:
        try:
            with httpx.stream("GET", f"{url}/events/stream", headers=headers, params=params, timeout=timeout) as r:
                out.status = r.status_code
                out.content_type = r.headers.get("content-type", "")
                if r.status_code != 200:
                    return
                event, data, ident = None, [], None
                for line in r.iter_lines():
                    if line.startswith(": checkpoint "):
                        out.checkpoints.append(int(line.split()[-1]))
                    elif line.startswith("id: "):
                        ident = int(line[4:])
                    elif line.startswith("event: "):
                        event = line[7:]
                    elif line.startswith("data: "):
                        data.append(line[6:])
                    elif line == "":
                        if event and event.startswith("tgzr."):
                            out.specials.append(event)
                        elif event:
                            out.events.append(json.loads("\n".join(data)))
                            out.ids.append(ident)
                        event, data, ident = None, [], None
                    if until is not None and until(out):
                        return
        except httpx.HTTPError:
            pass
        finally:
            out.done.set()

    th = threading.Thread(target=run, daemon=True)
    th.start()
    out.done.wait(timeout + 2)
    return out


def create(org, title: str) -> int:
    return org.commands.execute(ADMIN, "entities.Entity", "create", {"type": "project", "code": title}).position


def test_backlog_then_live_in_order(live_org, org, issuer):
    first = create(org, "a")
    create(org, "b")
    tok = bearer(issuer.token())
    threading.Timer(0.5, lambda: create(org, "live")).start()
    frames = read_stream(
        live_org,
        tok,
        {"after": first - 1, "event_types": "entities.Entity.Created"},
        until=lambda f: len(f.events) >= 3,
    )
    assert frames.status == 200 and frames.content_type.startswith("text/event-stream")
    assert [e["data"]["code"] for e in frames.events] == ["a", "b", "live"]
    assert frames.ids == sorted(frames.ids) and frames.ids[0] == first
    assert frames.events[0]["stream_type"] == "entities.Entity" and "traceparent" in frames.events[0]


def test_resume_with_last_event_id_misses_and_duplicates_nothing(live_org, org, issuer):
    tok = bearer(issuer.token())
    positions = [create(org, f"t{i}") for i in range(5)]
    part = read_stream(
        live_org, tok, {"after": 0, "event_types": "entities.Entity.Created"}, until=lambda f: len(f.events) >= 2
    )
    last = part.ids[-1]
    rest = read_stream(
        live_org,
        {**tok, "Last-Event-ID": str(last)},
        {"event_types": "entities.Entity.Created"},
        until=lambda f: len(f.events) >= 3,
    )
    assert part.ids[:2] + rest.ids == positions


def test_no_last_event_id_starts_at_the_head(live_org, org, issuer):
    create(org, "old")
    tok = bearer(issuer.token())
    threading.Timer(0.5, lambda: create(org, "new")).start()
    frames = read_stream(live_org, tok, {"event_types": "entities.Entity.Created"}, until=lambda f: f.events)
    assert [e["data"]["code"] for e in frames.events] == ["new"]


def test_checkpoint_comments_advance_past_filtered_events(live_org, org, issuer):
    tok = bearer(issuer.token())
    create(org, "x")
    head = org.store.max_position()
    frames = read_stream(
        live_org,
        tok,
        {"after": 0, "event_types": "directory.Person.Renamed"},
        until=lambda f: f.checkpoints and f.checkpoints[-1] >= head,
    )
    assert frames.events == [] and frames.checkpoints[-1] >= head


def test_events_are_filtered_by_read_permission(live_org, org, issuer):
    add_member(org, "taskonly", "tasks_reader")
    ada = org.commands.execute(ADMIN, "directory.Person", "register", {"name": "Ada", "email": "ada@x.io"}).aggregate_id
    org.catch_up()
    project = new_project(org)
    new_task(org, "visible", project, assignee=ada)
    grant(org, f"entity:{project}#viewer@group:tasks_reader#member")  # tasks are read where granted
    sync_access(org)
    head = org.store.max_position()
    frames = read_stream(
        live_org,
        bearer(issuer.token(sub="taskonly")),
        {"after": 0},
        until=lambda f: f.checkpoints and f.checkpoints[-1] >= head,
    )
    types = {e["stream_type"] for e in frames.events}
    # directory:read is bound to org member: every member reads people (M3 bindings).
    assert "tasks.Assignment" in types and "directory.Person" in types and "org.Member" not in types


def test_filters_by_stream_id(live_org, org, issuer):
    a = org.commands.execute(ADMIN, "entities.Entity", "create", {"type": "project", "code": "a"}).aggregate_id
    org.commands.execute(ADMIN, "entities.Entity", "create", {"type": "project", "code": "b"})
    org.commands.execute(ADMIN, "entities.Entity", "rename", {"code": "a2"}, a)
    head = org.store.max_position()
    frames = read_stream(
        live_org,
        bearer(issuer.token()),
        {"after": 0, "stream_ids": a},
        until=lambda f: f.checkpoints and f.checkpoints[-1] >= head,
    )
    assert {e["stream_id"] for e in frames.events} == {a} and len(frames.events) == 2


def test_the_stream_ends_when_the_token_expires(live_org, org, issuer):
    tok = bearer(issuer.token(exp_in=2))  # within the 30 s leeway on validation, but exp passes soon
    t0 = time.monotonic()
    frames = read_stream(live_org, tok, None, timeout=15)
    assert frames.specials == ["tgzr.token_expired"] and time.monotonic() - t0 < 10


def test_a_suspended_member_stops_receiving(live_org, org, issuer, monkeypatch):
    monkeypatch.setattr(stream_mod, "RECHECK_EVERY", 0.2)
    bob = add_member(org, "bob", "reader")
    tok = bearer(issuer.token(sub="bob"))
    threading.Timer(0.5, lambda: org.commands.execute(ADMIN, "org.Member", "suspend", {}, bob)).start()
    frames = read_stream(live_org, tok, None, timeout=10)
    assert frames.specials == ["tgzr.access_revoked"]


def test_refusals_are_problem_documents(live_org, org, issuer):
    r = httpx.get(f"{live_org}/events/stream")
    assert r.status_code == 401 and r.headers["content-type"].startswith("application/problem+json")
    assert r.json()["type"] == "https://tgzr.net/problems/unauthenticated"
    r = httpx.get(f"{live_org}/events/stream", headers=bearer(issuer.token(sub="eve")))
    assert r.status_code == 403 and r.json()["type"].endswith("/membership_required")
    r = httpx.get(f"{live_org}/events/stream", headers={**bearer(issuer.token()), "Last-Event-ID": "nope"})
    assert r.status_code == 422 and r.json()["type"].endswith("/validation")


@pytest.mark.parametrize("owner_reads", [True])
def test_user_documents_reach_their_owner_only(live_org, org, issuer, owner_reads):
    add_member(org, "bob", "reader")
    add_member(org, "carol", "reader")
    bob, carol = bearer(issuer.token(sub="bob")), bearer(issuer.token(sub="carol"))
    r = httpx.post(
        f"{live_org}/commands",
        json={"command": "user_documents.Document.create", "payload": {"app": "notes", "name": "n", "content": {}}},
        headers=bob,
    )
    assert r.status_code == 200, r.text
    head = org.store.max_position()

    def done(f):
        return f.checkpoints and f.checkpoints[-1] >= head

    mine = read_stream(live_org, bob, {"after": 0, "stream_types": "user_documents.Document"}, until=done)
    theirs = read_stream(live_org, carol, {"after": 0, "stream_types": "user_documents.Document"}, until=done)
    assert [e["event_type"] for e in mine.events] == ["user_documents.Document.Created"]
    assert theirs.events == []


def test_a_member_of_shot_a_never_receives_shot_b_events(live_org, org, issuer):
    """M3 acceptance: SSE filtered by the access closure."""
    org.seed_entity_types()
    org.commands.execute(
        ADMIN, "entities.EntityType", "define", {"name": "shot", "title": "Shot", "allowed_parents": ["project"]}
    )
    p = new_project(org, "P")

    def shot(code: str) -> str:
        return org.commands.execute(
            ADMIN, "entities.Entity", "create", {"type": "shot", "code": code, "parent_id": p}
        ).aggregate_id

    a, b = shot("A"), shot("B")
    add_member(org, "bob")
    org.commands.execute(
        ADMIN,
        "access.Tuple",
        "grant",
        {"object": f"entity:{a}", "relation": "viewer", "subject": "user:https://issuer.test|bob"},
    )
    org.catch_up()

    def live() -> None:
        org.commands.execute(ADMIN, "entities.Entity", "rename", {"code": "B2"}, b)
        org.commands.execute(ADMIN, "entities.Entity", "rename", {"code": "A2"}, a)

    threading.Timer(0.5, live).start()
    frames = read_stream(
        live_org,
        bearer(issuer.token(sub="bob")),
        {"after": 0, "stream_types": "entities.Entity"},
        until=lambda f: any(e["data"].get("code") == "A2" for e in f.events),
    )
    assert frames.status == 200
    assert {e["stream_id"] for e in frames.events} == {a}
    assert [e["data"]["code"] for e in frames.events] == ["A", "A2"]
