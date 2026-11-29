"""The access builtin wired into the org (M3 acceptance: relations on entities).

Transitional rule (M3 handoff): permissions granted by a principal's org roles
apply org-wide as in M2; relations decide for everyone else, on the object.
"""

from __future__ import annotations

import pytest
from org_conftest import ISSUER, bearer, command, member_token
from tgzr.orgs.org.auth import Forbidden, Principal, system_principal

A = system_principal("test")


def user(sub: str, *permissions: str) -> Principal:
    return Principal(issuer=ISSUER, subject=sub, app="test", permissions=frozenset(permissions))


def subject(sub: str) -> str:
    return f"user:{ISSUER}|{sub}"


def create(org, type_, code, parent=None) -> str:
    return org.commands.execute(
        A, "entities.Entity", "create", {"type": type_, "code": code, "parent_id": parent}
    ).aggregate_id


def grant(org, obj, relation, subj, who=A) -> None:
    org.commands.execute(who, "access.Tuple", "grant", {"object": obj, "relation": relation, "subject": subj})


@pytest.fixture
def studio(org):
    """Two projects with a task each; bob views P1, carol manages P2."""
    org.seed_entity_types()
    org.seed_access()
    p1, p2 = create(org, "project", "P1"), create(org, "project", "P2")
    t1, t2 = create(org, "task", "t1", p1), create(org, "task", "t2", p2)
    grant(org, f"entity:{p1}", "viewer", subject("bob"))
    grant(org, f"entity:{p2}", "manager", subject("carol"))
    org.catch_up()
    return org, {"p1": p1, "p2": p2, "t1": t1, "t2": t2}


def codes(rows) -> list[str]:
    return sorted(r.code for r in rows)


def test_a_project_viewer_sees_its_subtree_only(studio):
    org, ids = studio
    bob = user("bob")
    assert codes(org.queries.run(bob, "entities", "children", {})) == ["P1"]
    assert codes(org.queries.run(bob, "entities", "search", {"text": "t"})) == ["t1"]
    assert codes(org.queries.run(bob, "entities", "children", {"parent_id": ids["p2"]})) == []
    # Role holders keep seeing everything (transitional rule).
    reader = user("dora", "entities:read")
    assert codes(org.queries.run(reader, "entities", "children", {})) == ["P1", "P2"]


def test_viewers_cannot_write_and_the_refusal_names_the_entity(studio):
    org, ids = studio
    with pytest.raises(Forbidden) as e:
        org.commands.execute(user("bob"), "entities.Entity", "rename", {"code": "x"}, ids["t1"])
    assert e.value.object == f"entity:{ids['t1']}"
    assert "editor" in e.value.reason
    # A manager of P2 edits under P2 only.
    carol = user("carol")
    org.commands.execute(carol, "entities.Entity", "rename", {"code": "t2b"}, ids["t2"])
    create_under = {"type": "task", "code": "t3", "parent_id": ids["p2"]}
    org.commands.execute(carol, "entities.Entity", "create", create_under)
    with pytest.raises(Forbidden):
        org.commands.execute(carol, "entities.Entity", "rename", {"code": "nope"}, ids["t1"])
    with pytest.raises(Forbidden):  # top level: on org:self, entities:write is not bound to a member relation
        org.commands.execute(carol, "entities.Entity", "create", {"type": "project", "code": "P3"})


def test_managers_grant_on_their_subtree_only(studio):
    org, ids = studio
    carol = user("carol")
    grant(org, f"entity:{ids['t2']}", "viewer", subject("erin"), who=carol)
    with pytest.raises(Forbidden):
        grant(org, f"entity:{ids['t1']}", "viewer", subject("erin"), who=carol)
    org.catch_up()
    assert codes(org.queries.run(user("erin"), "entities", "search", {"text": "t"})) == ["t2"]


def test_inherited_holders_and_check(studio):
    org, ids = studio
    holders = org.queries.run(A, "access", "who", {"object": f"entity:{ids['t1']}"})
    bob = [h for h in holders if h.subject == subject("bob")]
    assert bob and bob[0].inherited_from == f"entity:{ids['p1']}"
    yes = org.queries.run(user("bob"), "access", "check", {"permission": "tasks:read", "object": f"entity:{ids['t1']}"})
    no = org.queries.run(user("bob"), "access", "check", {"permission": "tasks:write", "object": f"entity:{ids['t1']}"})
    assert yes.allowed and "viewer" in yes.reason
    assert not no.allowed and "contributor" in no.reason


def test_revoking_and_binding_overrides_take_effect(studio):
    org, ids = studio
    bob = user("bob")
    org.commands.execute(
        A,
        "access.Binding",
        "set",
        {"permission": "entities:read", "bindings": {"entity": ["editor"], "org": ["member"]}},
    )
    org.catch_up()
    assert codes(org.queries.run(bob, "entities", "children", {})) == []
    org.commands.execute(A, "access.Binding", "reset", {"permission": "entities:read"})
    org.catch_up()
    assert codes(org.queries.run(bob, "entities", "children", {})) == ["P1"]
    org.commands.execute(
        A, "access.Tuple", "revoke", {"object": f"entity:{ids['p1']}", "relation": "viewer", "subject": subject("bob")}
    )
    org.catch_up()
    assert codes(org.queries.run(bob, "entities", "children", {})) == []


def test_invalid_tuples_and_bindings_are_rejected(studio):
    from tgzr.orgs.org.modules import CommandRejected

    org, ids = studio
    with pytest.raises(CommandRejected):
        grant(org, f"entity:{ids['p1']}", "owner_of_everything", subject("bob"))
    with pytest.raises(CommandRejected):
        org.commands.execute(
            A, "access.Binding", "set", {"permission": "entities:read", "bindings": {"entity": ["boss"]}}
        )


def test_the_tasks_board_is_filtered_by_relations(studio):
    org, ids = studio
    assert [r.code for r in org.queries.run(user("bob"), "tasks", "board", {})] == ["t1"]
    assert sorted(r.code for r in org.queries.run(user("dora", "tasks:read"), "tasks", "board", {})) == ["t1", "t2"]


def test_events_are_isolated_between_projects(studio, client, issuer):
    org, ids = studio
    h = bearer(member_token(org, issuer, "bob"))
    r = client.get("/events", params={"after": 0, "limit": 1000, "stream_types": "entities.Entity"}, headers=h)
    assert r.status_code == 200
    seen = {e["stream_id"] for e in r.json()}
    assert seen == {ids["p1"], ids["t1"]}


def test_http_refusal_is_a_problem_naming_the_entity(studio, client, issuer):
    org, ids = studio
    h = bearer(member_token(org, issuer, "bob"))
    r = command(client, "entities.Entity.rename", {"code": "x"}, ids["t1"], headers=h)
    assert r.status_code == 403
    body = r.json()
    assert body["type"].endswith("permission_denied") and body["object"] == f"entity:{ids['t1']}"
    assert body["permission"] == "entities:write" and "editor" in body["detail"]


def test_roles_act_as_groups(studio):
    org, ids = studio
    gus = Principal(issuer=ISSUER, subject="gus", app="test", roles=frozenset({"compositors"}))
    with pytest.raises(Forbidden):
        org.commands.execute(gus, "entities.Entity", "rename", {"code": "c1"}, ids["t1"])
    grant(org, f"entity:{ids['p1']}", "editor", "group:compositors#member")
    org.catch_up()
    org.commands.execute(gus, "entities.Entity", "rename", {"code": "c1"}, ids["t1"])
    with pytest.raises(Forbidden):
        org.commands.execute(gus, "entities.Entity", "rename", {"code": "c2"}, ids["t2"])


def test_me_lists_groups_and_org_relations(studio, client, issuer):
    org, _ = studio
    h = bearer(member_token(org, issuer, "hana", "reader"))
    me = client.get("/me", headers=h).json()
    assert me["groups"] == ["reader"] and me["relations"] == ["member"]


def test_attention_counts_my_open_tasks(org, client, issuer):
    """desktop.md badges: org.attention sums Module(attention=fn); tasks counts open assigned tasks."""
    from org_conftest import add_member, new_project, new_task

    mid = add_member(org, "tess", "member")
    org.catch_up()
    pid = org.commands.execute(
        A, "directory.Person", "register", {"name": "Tess", "email": "tess2@x.io", "member_id": mid}
    ).aggregate_id
    org.catch_up()
    p = new_project(org)
    new_task(org, "a", p, assignee=pid)
    done = new_task(org, "b", p, assignee=pid)
    org.commands.execute(A, "tasks.Assignment", "complete", {}, done)
    org.catch_up()
    h = bearer(issuer.token(sub="tess"))
    r = client.post("/queries", json={"query": "org.attention", "params": {}}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["result"]["by_module"]["tasks"] == 1 and r.json()["result"]["count"] >= 1


def test_a_user_named_star_is_refused_but_a_stored_one_still_replays_and_revokes(studio):
    """'user:<issuer>|*' names nobody (every member is the userset org:self#member): refused;
    one stored before the check still replays and can be revoked (seen on a dev org)."""
    from tgzr.orgs.org.access import make_tuple
    from tgzr.orgs.org.modules import CommandRejected

    org, ids = studio
    star = f"user:{ISSUER}|*"
    with pytest.raises(CommandRejected, match="the subject is 'org:self#member'"):
        grant(org, f"entity:{ids['p1']}", "viewer", star)
    assert make_tuple(f"entity:{ids['p1']}", "viewer", star).subject.value == star  # replay still parses it
    grant(org, f"entity:{ids['p1']}", "viewer", "org:self#member")
    org.catch_up()
    assert codes(org.queries.run(user("zed"), "entities", "search", {"text": "t"})) == ["t1"]
