"""V3-D84 (v0.400): no roles. Org-level permissions come through relations on org:self, built in
or declared by modules (OrgRelationRef); TGZR_ORG_ACCESS_SEED holds tuples written once each."""

from __future__ import annotations

import pytest
from org_conftest import ISSUER, add_member, bearer, grant, make_org_settings, post_path, sync_access
from tgzr.orgs.contract import OrgRelationRef
from tgzr.orgs.eventstore import EventFilter
from tgzr.orgs.org.auth import Principal, system_principal
from tgzr.orgs.org.modules import Module, ModuleDefinitionError
from tgzr.orgs.org.org import Org

REGISTER = "/aggregates/directory.Person/commands/register"


def _user(sub: str) -> Principal:
    return Principal(issuer=ISSUER, subject=sub, app="test")


def _tuple_events(org: Org, text: str) -> list:
    from tgzr.orgs.org.access.tuples import parse_tuple

    return org.store.read(after=0, limit=100, filter=EventFilter.of(stream_ids=[parse_tuple(text).stream_id]))


# -- the module API ------------------------------------------------------------------------------


def test_org_relation_ref_names_the_relation():
    ref = OrgRelationRef("storage", "manager", title="Storage managers")
    assert ref.relation == "storage:manager"
    assert ref.tuple_for("group:td#member") == "org:self#storage:manager@group:td#member"
    with pytest.raises(ValueError, match="title"):
        OrgRelationRef("storage", "manager", title=" ")


def test_a_module_declares_only_its_own_org_relations():
    other = OrgRelationRef("tasks", "lead", title="Leads")
    with pytest.raises(ModuleDefinitionError, match="namespace"):
        Module(namespace="tickets", version="1.0", publisher="platform", org_relations=[other])


def test_declared_relations_extend_the_org_type(org):
    rels = org.access_model.relations_of("org")
    assert {"admin", "member", "reactor", "reactor_host", "directory:editor", "org:members_manager"} <= set(rels)
    assert "roles" not in org.registry.modules["org"].module.describe()


# -- decide: relations only ------------------------------------------------------------------------


def test_a_module_relation_grants_its_bound_permission_and_nothing_an_admin_binding_alone_grants(client, org, issuer):
    add_member(org, "hana", "hr")
    h = bearer(issuer.token(sub="hana"))
    r = post_path(client, REGISTER, json={"name": "Zoe", "email": "zoe@test.example"}, headers=h)
    assert r.status_code == 403
    assert r.json()["permission"] == "directory:write" and r.json()["object"] == "org:self"

    grant(org, "org:self#directory:editor@group:hr#member")
    sync_access(org)
    r = post_path(client, REGISTER, json={"name": "Zoe", "email": "zoe@test.example"}, headers=h)
    assert r.status_code == 200, r.text
    assert org.allows(_user("hana"), "directory:write")
    assert not org.allows(_user("hana"), "directory:admin")  # bound to admin only
    assert not org.allows(_user("hana"), "org:members:admin")
    me = client.get("/me", headers=h).json()
    assert me["groups"] == ["hr"] and me["relations"] == ["directory:editor", "member"]
    assert "directory:write" in me["permissions"] and "directory:admin" not in me["permissions"]


def test_the_bootstrap_admin_holds_every_permission(org):
    alice = _user("alice")  # in 'admins' (org fixture)
    assert org.access_summary(alice)["permissions"] == ["*"]
    assert org.allows(alice, "org:modules:admin") and org.allows(alice, "directory:admin")


def test_system_principals_keep_their_fixed_permissions(org):
    assert org.allows(system_principal("x", ("directory:*",)), "directory:write")
    assert not org.allows(system_principal("x", ("directory:*",)), "tasks:write")


# -- the seed ----------------------------------------------------------------------------------------


def _org(config, tmp_path, issuer, modules, **settings) -> Org:
    n = Org(make_org_settings(config, tmp_path, **settings), modules=modules, jwks_fetch=issuer.jwks)
    n.migrate()
    return n


def test_default_seed(org):
    for text in ("org:self#member@*", "org:self#admin@group:admins#member"):
        assert len(_tuple_events(org, text)) == 1
    assert org.seed_access() == []  # written once


def test_a_seed_restricting_membership_to_a_group(config, tmp_path, issuer, first_party_modules):
    seed = ["org:self#member@group:staff#member", "org:self#admin@group:admins#member"]
    n = _org(config, tmp_path, issuer, first_party_modules, access_seed=seed)
    try:
        assert n.seed_access() == seed
        add_member(n, "outsider")
        add_member(n, "insider", "staff")
        assert not n.allows(_user("outsider"), "directory:read")
        assert n.allows(_user("insider"), "directory:read")
    finally:
        n.close()


def test_a_revoked_seed_tuple_is_not_seeded_again(org):
    org.commands.execute(
        system_principal("test"),
        "access.Tuple",
        "revoke",
        {"object": "org:self", "relation": "member", "subject": "*"},
    )
    assert org.seed_access() == []
    assert [e.event_type for e in _tuple_events(org, "org:self#member@*")] == [
        "access.Tuple.Written",
        "access.Tuple.Deleted",
    ]


def test_a_seed_tuple_for_a_module_not_installed_waits(config, tmp_path, issuer, first_party_modules, caplog):
    import tgzr.orgs.modules.storage.server as storage

    text = "org:self#storage:manager@group:td#member"
    settings = {"access_seed": ["org:self#member@*", text]}
    n = _org(config, tmp_path, issuer, first_party_modules, **settings)
    try:
        with caplog.at_level("INFO"):
            assert n.seed_access() == ["org:self#member@*"]
        assert f"access seed: {text} waits" in caplog.text
    finally:
        n.close()
    # The module installed, the org started again: written once.
    n = _org(config, tmp_path, issuer, [*first_party_modules, storage.module], **settings)
    try:
        assert n.seed_access() == [text]
        assert n.seed_access() == []
        add_member(n, "tom", "td")
        assert n.allows(_user("tom"), "storage:admin")
    finally:
        n.close()


def test_an_invalid_seed_tuple_stops_the_start(config, tmp_path, issuer, first_party_modules):
    from tgzr.orgs.org.org import OrgError

    n = _org(config, tmp_path, issuer, first_party_modules, access_seed=["org:self#member"])
    try:
        with pytest.raises(OrgError, match="TGZR_ORG_ACCESS_SEED"):
            n.seed_access()
    finally:
        n.close()


# -- review by admins -------------------------------------------------------------------------------


def test_org_relations_lists_titles_permissions_and_holders(client, org, issuer):
    grant(org, "org:self#directory:editor@group:hr#member")
    sync_access(org)
    rows = {
        r["relation"]: r for r in client.get("/queries/access/org_relations", headers=bearer(issuer.token())).json()
    }
    editor = rows["directory:editor"]
    assert editor["title"] == "Directory editors" and editor["module"] == "directory" and editor["installed"]
    assert editor["permissions"] == [{"permission": "directory:write", "overridden": False}]
    assert editor["holders"] == ["group:hr#member"]
    assert rows["admin"]["holders"] == ["group:admins#member"]
    assert rows["member"]["holders"] == ["*"]
    assert {"permission": "directory:read", "overridden": False} in rows["member"]["permissions"]
    perms = {
        r["permission"]: r for r in client.get("/queries/access/permissions", headers=bearer(issuer.token())).json()
    }
    assert perms["directory:write"]["org"] == ["admin", "directory:editor"]
    assert perms["tasks:read"]["entity"] == ["viewer"] and perms["tasks:read"]["org"] == ["member"]


def test_tuples_of_an_uninstalled_module_show_as_not_installed_and_grant_nothing(
    config, tmp_path, issuer, first_party_modules
):
    import tgzr.orgs.modules.storage.server as storage
    from tgzr.orgs.contract.builtins import access

    n = _org(config, tmp_path, issuer, [*first_party_modules, storage.module])
    try:
        n.seed_access()
        add_member(n, "tom", "td")
        grant(n, "org:self#storage:manager@group:td#member")
        sync_access(n)
        assert n.allows(_user("tom"), "storage:admin")
    finally:
        n.close()
    n = _org(config, tmp_path, issuer, first_party_modules)
    try:
        n.catch_up()
        rows = {r.relation: r for r in n.queries.run(system_principal("test"), "access", "org_relations", {})}
        gone = rows["storage:manager"]
        assert gone.installed is False and gone.title == "relation not installed"
        assert gone.holders == ["group:td#member"] and gone.permissions == []
        assert isinstance(gone, access.OrgRelationRow)
        assert not n.allows(_user("tom"), "storage:admin")
    finally:
        n.close()


# -- no org carried over (V3-D85) ----------------------------------------------------------------


def test_a_new_log_starts_with_the_marker(org):
    first = org.store.read(after=0, limit=1)[0]
    assert first.event_type == "org.Log.Started" and first.data["format"] == 1


def test_a_log_written_before_0400_is_refused(config, tmp_path, issuer, first_party_modules):
    from tgzr.orgs.org import migrations
    from tgzr.orgs.org.org import OrgError

    n = Org(make_org_settings(config, tmp_path), modules=first_party_modules, jwks_fetch=issuer.jwks)
    try:
        # A pre-0.400 log: events, but no org.Log.Started first.
        migrations.upgrade(n.engine, "core", migrations.CORE_VERSIONS)
        n.commands.execute(system_principal("test"), "org.Member", "invite", {"email": "old@test.example"})
        with pytest.raises(OrgError, match="written before tgzr 0.400"):
            n.migrate()
        with pytest.raises(OrgError, match="Create a new org"):
            n.start()
    finally:
        n.close()


@pytest.mark.parametrize("command", [["migrate"], ["run", "--no-supervisor"]])
def test_the_cli_refuses_an_old_log_in_one_line(command, config, tmp_path, issuer, first_party_modules, monkeypatch):
    """Not "run migrate first" (it cannot help), and no traceback."""
    from click.testing import CliRunner
    from tgzr.orgs.org import cli, migrations

    n = Org(make_org_settings(config, tmp_path), modules=first_party_modules, jwks_fetch=issuer.jwks)
    migrations.upgrade(n.engine, "core", migrations.CORE_VERSIONS)
    n.commands.execute(system_principal("test"), "org.Member", "invite", {"email": "old@test.example"})
    monkeypatch.setattr(cli, "_org", lambda **kw: n)  # the command closes it
    r = CliRunner().invoke(cli.main, command)
    assert r.exit_code == 1 and isinstance(r.exception, SystemExit)
    assert r.output.startswith("Error: This org's log was written before tgzr 0.400")
    assert "Create a new org" in r.output and "pending migrations" not in r.output
