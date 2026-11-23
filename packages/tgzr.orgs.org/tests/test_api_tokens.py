"""Org API tokens (D40): service, auth path, subscriptions, CLI and admin API."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import tgzr.orgs.org.api.ws as ws_mod
import tgzr.orgs.org.cli as cli_mod
from click.testing import CliRunner
from org_conftest import ROLE_PERMISSIONS, bearer, member_token, store_roles
from sqlalchemy import update
from starlette.websockets import WebSocketDisconnect
from tgzr.orgs.org.auth import AuthError, Forbidden, system_principal
from tgzr.orgs.org.org import Org
from tgzr.orgs.org.tokens import TokenError, UnknownToken, api_tokens, parse_duration

ADMIN = system_principal("test")


def _token(org, *roles: str, name: str = "proc", **kw) -> tuple[str, str]:
    tok, plaintext = org.tokens.create(name, list(roles or ["member"]), created_by="test", **kw)
    return tok.id, plaintext


# -- service ------------------------------------------------------------------------


def test_create_authenticate_and_resolve_roles(org):
    tid, plaintext = _token(org, "member")
    assert plaintext.startswith(f"tgzr_{tid}_")
    p = org.authenticator.authenticate(plaintext)
    assert (p.issuer, p.subject, p.app, p.actor) == ("org", f"token:{tid}", "proc", f"org|token:{tid}")
    assert p.roles == {"member"} and p.allows("tasks:write") and not p.allows("org:events:read")
    # Only the hash is stored.
    with org.engine.connect() as conn:
        stored = conn.execute(api_tokens.select()).first()
    assert plaintext.split("_", 2)[2] not in str(tuple(stored))  # the secret may contain "_"
    assert [t.id for t in org.tokens.list()] == [tid]


def test_permissions_follow_the_current_role_definition(org):
    _, plaintext = _token(org, "reader")
    assert not org.authenticator.authenticate(plaintext).allows("tasks:write")
    store_roles(org, {"reader": ["tasks:*"]})
    assert org.authenticator.authenticate(plaintext).allows("tasks:write")


def test_every_bad_token_gets_the_same_401(org):
    tid, plaintext = _token(org)
    revoked_id, revoked = _token(org, name="old")
    org.tokens.revoke(revoked_id)
    expired_id, expired = _token(org, name="exp", expires_in=timedelta(hours=1))
    with org.engine.begin() as conn:
        conn.execute(
            update(api_tokens)
            .where(api_tokens.c.id == expired_id)
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    bad = [
        plaintext[:-1] + ("A" if plaintext[-1] != "A" else "B"),  # wrong secret
        f"tgzr_{'0' * 12}_{plaintext.split('_', 2)[2]}",  # unknown id
        "tgzr_garbage",
        revoked,
        expired,
    ]
    for t in bad:
        with pytest.raises(AuthError, match="^invalid API token$"):
            org.authenticator.authenticate(t)
    statuses = {t.id: t.status for t in org.tokens.list()}
    assert statuses == {tid: "active", revoked_id: "revoked", expired_id: "expired"}


def test_create_validation(org):
    with pytest.raises(TokenError, match="unknown role"):
        org.tokens.create("x", ["nope"], created_by="test")
    with pytest.raises(TokenError, match="at least one role"):
        org.tokens.create("x", [], created_by="test")
    with pytest.raises(TokenError, match="name"):
        org.tokens.create("  ", ["member"], created_by="test")
    with pytest.raises(UnknownToken):
        org.tokens.revoke("ffffffffffff")
    assert parse_duration("90d") == timedelta(days=90) and parse_duration("12h") == timedelta(hours=12)
    assert parse_duration("7") == timedelta(days=7)
    with pytest.raises(TokenError):
        parse_duration("soon")


def test_revoke_is_idempotent(org):
    tid, _ = _token(org)
    first = org.tokens.revoke(tid).revoked_at
    assert org.tokens.revoke(tid).revoked_at == first


def test_grant_cap_and_no_tokens_from_tokens(org, issuer):
    member = org.authenticator.authenticate(member_token(org, issuer, "m", "member"))
    # member lacks org:tokens:admin
    with pytest.raises(Forbidden):
        org.tokens.create("x", ["reader"], created_by=member.actor, grantor=member)
    store_roles(
        org,
        {k: v for k, v in ROLE_PERMISSIONS.items() if k != "admin"}
        | {"token_admin": ["org:tokens:admin", "tasks:read"]},
    )
    ta = org.authenticator.authenticate(member_token(org, issuer, "ta", "token_admin"))
    assert org.tokens.grantable_roles(ta) == ["tasks_reader", "token_admin"]  # never "member"
    org.tokens.create("x", ["tasks_reader"], created_by=ta.actor, grantor=ta)
    with pytest.raises(Forbidden, match="beyond your own permissions: member"):
        org.tokens.create("x", ["member"], created_by=ta.actor, grantor=ta)
    _, admin_tok = _token(org, "admin", name="admin-token")
    tp = org.authenticator.authenticate(admin_tok)
    with pytest.raises(Forbidden, match="cannot create API tokens"):
        org.tokens.create("x", ["reader"], created_by=tp.actor, grantor=tp)


# -- HTTP and subscriptions --------------------------------------------------------------


def test_commands_and_queries_with_a_token(client, org):
    tid, plaintext = _token(org, "member")
    r = client.post("/aggregates/tasks.Task/commands/create", json={"title": "t"}, headers=bearer(plaintext))
    assert r.status_code == 201, r.text
    ev = org.store.read(after=r.json()["position"] - 1, limit=1)[0]
    assert (ev.actor, ev.app) == (f"org|token:{tid}", "proc")
    r = client.get("/queries/tasks/board", headers=bearer(plaintext), params={"min_position": r.json()["position"]})
    assert r.status_code == 200 and r.json()[0]["title"] == "t"
    me = client.get("/me", headers=bearer(plaintext)).json()
    assert me["subject"] == f"token:{tid}" and me["roles"] == ["member"]
    _, reader = _token(org, "reader", name="ro")
    r = client.post("/aggregates/tasks.Task/commands/create", json={"title": "t"}, headers=bearer(reader))
    assert r.status_code == 403
    org.tokens.revoke(tid)
    assert client.get("/me", headers=bearer(plaintext)).status_code == 401


def test_subscription_filtered_and_closed_on_revoke(client, org, monkeypatch):
    monkeypatch.setattr(ws_mod, "TOKEN_RECHECK_EVERY", 0.0)
    pid = org.commands.execute(ADMIN, "directory.Person", "register", {"name": "A", "email": "a@x.io"}).aggregate_id
    org.catch_up()
    last = org.commands.execute(ADMIN, "tasks.Task", "create", {"title": "t", "assignee_id": pid}).position
    tid, plaintext = _token(org, "tasks_reader")
    with client.websocket_connect("/subscribe") as ws:
        ws.send_json({"token": plaintext, "after": 0})
        assert ws.receive_json()["type"] == "ready"
        events = []
        while True:
            msg = ws.receive_json()
            if msg["type"] == "event":
                events.append(msg["event"])
            if msg["type"] == "checkpoint" and msg["position"] >= last:
                break
        assert events and all(e["aggregate_type"] == "tasks.Task" for e in events)
        org.tokens.revoke(tid)
        with pytest.raises(WebSocketDisconnect) as exc:
            while True:
                msg = ws.receive_json()
                if msg["type"] == "error":
                    assert msg["detail"].startswith("unauthorized")
        assert exc.value.code == 4401


# -- admin API ---------------------------------------------------------------------------


def test_admin_api(client, org, issuer):
    admin = bearer(issuer.token())
    r = client.post("/admin/tokens", json={"name": "proc", "roles": ["member"], "expires_in_days": 30}, headers=admin)
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["token"].startswith("tgzr_") and created["status"] == "active"
    assert created["created_by"] == "https://issuer.test|alice" and created["expires_at"]
    listing = client.get("/admin/tokens", headers=admin).json()
    assert [t["id"] for t in listing] == [created["id"]] and "token" not in listing[0]
    assert client.get("/me", headers=bearer(created["token"])).status_code == 200
    assert client.delete(f"/admin/tokens/{created['id']}", headers=admin).status_code == 204
    assert client.delete(f"/admin/tokens/{created['id']}", headers=admin).status_code == 204
    assert client.get("/admin/tokens", headers=admin).json()[0]["status"] == "revoked"
    assert client.delete("/admin/tokens/ffffffffffff", headers=admin).status_code == 404
    assert client.post("/admin/tokens", json={"name": "x", "roles": ["nope"]}, headers=admin).status_code == 422
    assert client.post("/admin/tokens", json={"name": "x", "roles": []}, headers=admin).status_code == 422


def test_admin_api_forbidden(client, org, issuer):
    member = bearer(member_token(org, issuer, "m", "member"))
    assert client.get("/admin/tokens", headers=member).status_code == 403
    assert client.post("/admin/tokens", json={"name": "x", "roles": ["reader"]}, headers=member).status_code == 403
    assert client.delete("/admin/tokens/ffffffffffff", headers=member).status_code == 403
    _, admin_tok = _token(org, "admin", name="admin-token")
    r = client.post("/admin/tokens", json={"name": "x", "roles": ["reader"]}, headers=bearer(admin_tok))
    assert r.status_code == 403 and "cannot create" in r.json()["detail"]
    assert client.get("/admin/tokens", headers=bearer(admin_tok)).status_code == 200


# -- CLI ------------------------------------------------------------------------------------


def test_cli(org, org_settings, first_party_modules, issuer, monkeypatch):
    monkeypatch.setattr(
        cli_mod, "_org", lambda **kw: Org(org_settings, modules=first_party_modules, jwks_fetch=issuer.jwks)
    )
    runner = CliRunner()
    r = runner.invoke(cli_mod.main, ["tokens", "create", "proc", "--role", "member", "--expires-in", "90d"])
    assert r.exit_code == 0, r.output
    plaintext = r.stdout.strip().splitlines()[-1]
    assert plaintext.startswith("tgzr_")
    p = org.authenticator.authenticate(plaintext)
    out = runner.invoke(cli_mod.main, ["tokens", "list"]).output
    tid = p.subject.removeprefix("token:")
    assert tid in out and "active" in out and "org|cli" in out and plaintext not in out
    assert "revoked" in runner.invoke(cli_mod.main, ["tokens", "revoke", tid]).output
    assert "revoked" in runner.invoke(cli_mod.main, ["tokens", "list"]).output
    bad = runner.invoke(cli_mod.main, ["tokens", "create", "x", "--role", "nope"])
    assert bad.exit_code != 0 and "unknown role" in bad.output
