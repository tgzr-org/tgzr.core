"""M2 acceptance at the org (milestones.md M2; api.md): the command and query
envelopes, idempotency keys, problem documents, schemas, services."""

from __future__ import annotations

import re
from pathlib import Path

from org_conftest import add_service, bearer, command, member_token, service_token
from tgzr.orgs.org.auth import system_principal

ADMIN = system_principal("test")
PROBLEM = "https://tgzr.net/problems/"


def test_a_command_through_the_envelope(client, issuer, org):
    r = command(client, "entities.Entity.create", {"type": "project", "code": "layout"}, headers=bearer(issuer.token()))
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"command_id", "aggregate_id", "position", "events", "replayed"}
    assert body["replayed"] is False and len(body["events"]) == 1 and body["position"] >= 1
    ev = org.store.read(after=body["position"] - 1, limit=1)[0]
    assert ev.event_id == body["events"][0] and ev.command_id == body["command_id"]


def test_an_idempotent_replay_returns_the_original_even_after_changes(client, issuer, org):
    h = bearer(issuer.token())
    first = command(client, "entities.Entity.create", {"type": "project", "code": "a"}, headers=h, key="k-1")
    head = org.store.max_position()
    again = command(client, "entities.Entity.create", {"type": "project", "code": "a"}, headers=h, key="k-1")
    assert again.status_code == 200 and again.headers["Idempotent-Replayed"] == "true"
    assert again.json() == {**first.json(), "replayed": True}
    assert org.store.max_position() == head  # nothing appended

    # The aggregate moves on; replaying the rename still answers the original result.
    tid = first.json()["aggregate_id"]
    rename = command(client, "entities.Entity.rename", {"code": "b"}, tid, headers=h, key="k-2")
    command(client, "entities.Entity.archive", {}, tid, headers=h)
    replay = command(client, "entities.Entity.rename", {"code": "b"}, tid, headers=h, key="k-2")
    assert replay.json()["position"] == rename.json()["position"] and replay.json()["replayed"] is True


def test_a_reused_key_with_another_request_is_refused(client, issuer):
    h = bearer(issuer.token())
    assert (
        command(client, "entities.Entity.create", {"type": "project", "code": "a"}, headers=h, key="k").status_code
        == 200
    )
    r = command(client, "entities.Entity.create", {"type": "project", "code": "other"}, headers=h, key="k")
    assert r.status_code == 422 and r.headers["content-type"].startswith("application/problem+json")
    assert r.json()["type"] == PROBLEM + "idempotency_key_reused"


def test_keys_are_scoped_to_the_principal(client, issuer, org):
    a = command(
        client, "entities.Entity.create", {"type": "project", "code": "a"}, headers=bearer(issuer.token()), key="same"
    )
    bob = bearer(member_token(org, issuer, "bob", "member"))
    b = command(client, "entities.Entity.create", {"type": "project", "code": "a"}, headers=bob, key="same")
    assert b.json()["replayed"] is False and b.json()["aggregate_id"] != a.json()["aggregate_id"]


def test_permission_denied_names_the_permission_and_object(client, issuer, org):
    reader = bearer(member_token(org, issuer, "rita", "reader"))
    r = command(client, "entities.Entity.create", {"type": "project", "code": "x"}, headers=reader)
    assert r.status_code == 403
    p = r.json()
    assert p["type"] == PROBLEM + "permission_denied" and p["title"] == "Permission denied"
    assert p["permission"] == "entities:write" and p["object"] == "org:self"
    assert p["detail"].startswith("entities:write is needed on org:self")


def test_other_problem_types(client, issuer):
    h = bearer(issuer.token())
    cases = [
        (command(client, "entities.Entity.nope", {}, "x", headers=h), 404, "not_found"),
        (command(client, "entities.Entity.create", {"type": "project", "code": ""}, headers=h), 422, "validation"),
        (
            command(client, "entities.Entity.rename", {"code": "b"}, "00000000-0000-0000-0000-000000000000", headers=h),
            404,
            "not_found",
        ),
        (client.post("/commands", json={"command": "bad"}, headers=h), 422, "validation"),
        (client.get("/me"), 401, "unauthenticated"),
    ]
    for r, status, code in cases:
        assert r.status_code == status, r.text
        assert r.json()["type"] == PROBLEM + code, r.text
        assert r.json()["detail"]


def test_expected_version_refuses_a_moved_aggregate(client, issuer):
    h = bearer(issuer.token())
    tid = command(client, "entities.Entity.create", {"type": "project", "code": "a"}, headers=h).json()["aggregate_id"]
    assert (
        command(client, "entities.Entity.rename", {"code": "b"}, tid, headers=h, expected_version=1).status_code == 200
    )
    r = command(client, "entities.Entity.rename", {"code": "c"}, tid, headers=h, expected_version=1)
    assert r.status_code == 409 and r.json()["type"] == PROBLEM + "conflict"


def test_the_query_envelope(client, issuer):
    h = bearer(issuer.token())
    pos = command(client, "entities.Entity.create", {"type": "project", "code": "a"}, headers=h).json()["position"]
    r = client.post("/queries", json={"query": "entities.children", "params": {}, "min_position": pos}, headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["position"] >= pos and [row["code"] for row in body["result"]] == ["a"]
    r = client.post("/queries", json={"query": "entities.children", "min_position": 10**9}, headers=h)
    assert r.status_code == 503 and r.headers["retry-after"] and r.json()["type"] == PROBLEM + "projection_lagging"


def test_event_schemas_are_served_and_listed(client, issuer):
    r = client.get("/schemas/tasks.Assignment.Assigned/v1")
    assert r.status_code == 200 and r.json()["x-tgzr-event-type"] == "tasks.Assignment.Assigned"
    assert client.get("/schemas/tasks.Assignment.Assigned/v9").status_code == 404
    mods = {m["namespace"]: m for m in client.get("/modules", headers=bearer(issuer.token())).json()}
    (task,) = mods["tasks"]["aggregates"]
    created = next(e for e in task["events"] if e["type"] == "tasks.Assignment.Assigned")
    assert created["schema"] == "/schemas/tasks.Assignment.Assigned/v1"
    people = mods["directory"]["aggregates"][0]["events"]
    reg = next(e for e in people if e["type"] == "directory.Person.Registered")
    schema = client.get(reg["schema"]).json()
    assert schema["properties"]["name"]["x-tgzr-personal"] is True


def test_a_service_authenticates_and_acts_with_its_roles(client, issuer, org):
    add_service(org, "reactor-1", "member")
    h = bearer(service_token(issuer, "reactor-1"))
    me = client.get("/me", headers=h).json()
    assert me["kind"] == "service" and me["roles"] == ["member"]
    r = command(client, "entities.Entity.create", {"type": "project", "code": "from a reactor"}, headers=h, key="evt-1")
    assert r.status_code == 200
    ev = org.store.read(after=r.json()["position"] - 1, limit=1)[0]
    assert ev.actor == "https://issuer.test|reactor-1" and ev.app == "reactor-1"


def test_a_removed_service_is_refused_at_once(client, issuer, org):
    sid = add_service(org, "reactor-2", "member")
    h = bearer(service_token(issuer, "reactor-2"))
    assert client.get("/me", headers=h).status_code == 200
    org.commands.execute(ADMIN, "org.Service", "remove", {}, sid)
    org.catch_up()
    r = client.get("/me", headers=h)
    assert r.status_code == 403 and r.json()["type"] == PROBLEM + "membership_required"


def test_old_org_api_tokens_are_refused_with_the_way_forward(client):
    r = client.get("/me", headers=bearer("tgzr_0123456789ab_secret"))
    assert r.status_code == 401 and "services create" in r.json()["detail"]


def test_no_tgzr_token_code_is_left():
    """V3-D12: the tgzr_<id>_<secret> tokens, their table and routes are gone."""
    src = Path(__file__).resolve().parents[1] / "src"
    offenders = []
    for py in src.rglob("*.py"):
        text = py.read_text(encoding="utf-8")
        if re.search(r"api_tokens|TokenService|/admin/tokens|org_api_tokens", text):
            offenders.append(py.name)
    assert offenders == []
