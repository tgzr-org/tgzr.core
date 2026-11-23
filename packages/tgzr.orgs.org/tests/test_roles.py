"""Org roles as events (D46): built-in 'org' module, seed fallback, RoleBook."""

from __future__ import annotations

import logging

import pytest
from org_conftest import ROLE_PERMISSIONS, add_service, bearer, member_token, post_path, service_token, store_roles
from sqlalchemy import delete, update
from tgzr.libs.nice.tools.remote_ui import RemoteUI, validate
from tgzr.orgs.org.auth import Principal, system_principal
from tgzr.orgs.org.bus import CommandResult
from tgzr.orgs.org.modules import CommandRejected, Module
from tgzr.orgs.org.modules.loader import ModuleLoadError, check_module
from tgzr.orgs.org.org import Org
from tgzr.orgs.org.projections import projection_positions
from tgzr.orgs.org.roles import RoleBook, org_roles

ADMIN = system_principal("test")


def _run(org: Org, principal: Principal, command: str, payload: dict, role_id: str | None = None) -> CommandResult:
    r = org.commands.execute(principal, "org.Role", command, payload, role_id)
    org.projections.get("org.roles").catch_up()
    org.roles.refresh()
    return r


def _member(org: Org, issuer) -> Principal:
    return org.authenticator.authenticate(member_token(org, issuer, "m", "member"))


def test_builtin_module_is_always_loaded(org):
    assert org.registry.modules["org"].source == "core"
    assert ("org.Role", "create") in org.registry.commands
    assert ("org", "admin") in org.registry.pages


def test_org_namespace_is_reserved(org_settings):
    with pytest.raises(ModuleLoadError, match="reserved"):
        check_module(Module(namespace="org", version="1.0", publisher="platform"), org_settings)


def test_seed_applies_until_the_first_role_event(org, issuer):
    assert org.roles.source == "seed"
    assert org.roles.snapshot()["admin"] == {"*"}
    assert org.roles.snapshot()["member"] == set(ROLE_PERMISSIONS["member"])
    assert _member(org, issuer).allows("tasks:write")

    _run(org, ADMIN, "create", {"name": "reactor", "permissions": ["tasks:read"]})
    assert org.roles.source == "events"
    assert set(org.roles.snapshot()) == {"admin", "reactor"}  # the seed roles stop applying
    assert not _member(org, issuer).allows("tasks:read")


def test_deleting_every_role_does_not_bring_back_the_seed(org, issuer):
    rid = _run(org, ADMIN, "create", {"name": "member", "permissions": ["tasks:read"]}).aggregate_id
    assert _member(org, issuer).permissions == {"tasks:read"}
    _run(org, ADMIN, "delete", {}, rid)
    assert org.roles.source == "events"
    assert org.roles.snapshot() == {"admin": {"*"}}
    assert _member(org, issuer).permissions == frozenset()
    # The name can be used again, by a new role.
    new = _run(org, ADMIN, "create", {"name": "member", "permissions": ["directory:read"]}).aggregate_id
    assert new != rid and _member(org, issuer).permissions == {"directory:read"}
    with pytest.raises(CommandRejected, match="deleted"):
        _run(org, ADMIN, "set_permissions", {"permissions": []}, rid)


def test_set_permissions_and_validation(org, issuer):
    rid = _run(org, ADMIN, "create", {"name": "member", "permissions": "tasks:read, directory:read"}).aggregate_id
    assert _member(org, issuer).permissions == {"tasks:read", "directory:read"}
    _run(org, ADMIN, "set_permissions", {"permissions": ["tasks:*"]}, rid)
    assert _member(org, issuer).allows("tasks:write") and not _member(org, issuer).allows("directory:read")
    with pytest.raises(CommandRejected, match="already exists"):
        _run(org, ADMIN, "create", {"name": "member", "permissions": []})
    with pytest.raises(CommandRejected, match="built in"):
        _run(org, ADMIN, "create", {"name": "admin", "permissions": []})
    with pytest.raises(CommandRejected, match="lowercase"):
        _run(org, ADMIN, "create", {"name": "Bad Name", "permissions": []})
    with pytest.raises(CommandRejected, match="invalid permission"):
        _run(org, ADMIN, "create", {"name": "x", "permissions": ["tasks"]})


def test_edits_are_capped_to_the_callers_permissions(org):
    rid = _run(org, ADMIN, "create", {"name": "wide", "permissions": ["directory:read"]}).aggregate_id
    editor = Principal("t", "e", "", frozenset({"roles"}), frozenset({"org:roles:admin", "tasks:*"}))
    _run(org, editor, "create", {"name": "narrow", "permissions": ["tasks:read"]})
    with pytest.raises(CommandRejected, match=r"beyond your own permissions: \*"):
        _run(org, editor, "create", {"name": "escalate", "permissions": ["*"]})
    with pytest.raises(CommandRejected, match="beyond your own permissions: directory:read"):
        _run(org, editor, "set_permissions", {"permissions": ["tasks:read"]}, rid)  # holds a permission they lack
    with pytest.raises(CommandRejected, match="beyond your own permissions"):
        _run(org, editor, "delete", {}, rid)


def test_services_follow_stored_roles(org, issuer):
    add_service(org, "proc", "reader")
    tok = service_token(issuer, "proc")
    assert org.authenticator.authenticate(tok).allows("tasks:read")
    store_roles(org, {"reader": ["directory:read"]})
    p = org.authenticator.authenticate(tok)
    assert p.kind == "service" and p.allows("directory:read") and not p.allows("tasks:read")


def test_seed_admin_entry_is_ignored(org_settings, caplog):
    with caplog.at_level(logging.WARNING):
        book = RoleBook({"admin": ["tasks:read"], "member": ["tasks:read"]})
    assert book.snapshot() == {"admin": {"*"}, "member": {"tasks:read"}}
    assert "built in" in caplog.text


def test_snapshot_survives_a_rebuild_in_progress(org):
    store_roles(org, {"member": ["tasks:read"]})
    # What rebuild() does first: empty the table, reset the position.
    with org.engine.begin() as conn:
        conn.execute(delete(org_roles))
        conn.execute(update(projection_positions).where(projection_positions.c.name == "org.roles").values(position=0))
    org.roles.refresh()
    assert org.roles.source == "events" and org.roles.snapshot()["member"] == {"tasks:read"}
    org.projections.get("org.roles").catch_up()
    org.roles.refresh()
    assert org.roles.snapshot()["member"] == {"tasks:read"}


# -- HTTP -------------------------------------------------------------------------------


def test_roles_query(client, issuer, org):
    rows = client.get("/queries/org/roles", headers=bearer(issuer.token())).json()
    assert rows[0] == {"name": "admin", "permissions": ["*"], "source": "builtin", "role_id": None}
    assert {r["name"]: r["source"] for r in rows[1:]} == {n: "seed" for n in ROLE_PERMISSIONS if n != "admin"}
    member = bearer(member_token(org, issuer, "m", "member"))
    assert client.get("/queries/org/roles", headers=member).status_code == 403


def test_admin_page(client, org, issuer):
    member = bearer(member_token(org, issuer, "m", "member"))
    assert client.get("/pages/org/admin", headers=member).status_code == 403
    admin = bearer(issuer.token())
    doc = client.get("/pages/org/admin", headers=admin).json()
    validate(doc, RemoteUI.catalog())
    text = str(doc)
    assert "seed-banner" in text and "keep-seed" in text and "save-member" in text

    # The page's actions post to the command routes: do what "Save" on a seed role does.
    r = post_path(
        client,
        "/aggregates/org.Role/commands/create",
        json={"name": "member", "permissions": ["tasks:read"]},
        headers=admin,
    )
    assert r.status_code == 200, r.text
    doc = client.get("/pages/org/admin", headers=admin).json()  # waits for the projection
    text = str(doc)
    assert "seed-banner" not in text and "delete-member" in text and "save-reader" not in text
    assert client.get("/me", headers=member).json()["permissions"] == ["tasks:read"]
    r = post_path(
        client, "/aggregates/org.Role/commands/create", json={"name": "member", "permissions": []}, headers=admin
    )
    assert r.status_code == 400 and "already exists" in r.json()["detail"]
