"""The closure index: inheritance, includes, groups, Moved and Created (M3 acceptance),
on SQLite and PostgreSQL. Each scenario is also checked against the reference."""

from __future__ import annotations

import pytest
from ac_access import World, create_all, entities_ancestors, entities_tree
from sqlalchemy import func, select
from tgzr.orgs.org.access import Bindings, access_md
from tgzr.orgs.org.access.closure import access_closure, access_memberships
from tgzr.orgs.org.access.reference import reference_check, reference_holds

ALICE = "user:https://id.example.net|alice"
BOB = "user:https://id.example.net|bob"
CAROL = "user:https://id.example.net|carol"

BINDINGS = Bindings(
    {
        "tasks:read": {"entity": "viewer", "org": "member"},
        "tasks:write": {"entity": "editor", "org": "admin"},
        "tasks:own": {"entity": "owner"},
        "access:admin": {"org": "admin"},
    }
)


@pytest.fixture
def world(engine):
    with engine.begin() as conn:
        create_all(conn)
        yield World(conn)


def allowed(w: World, subject: str | list[str], permission: str, obj: str) -> bool:
    subjects = [subject] if isinstance(subject, str) else subject
    got = w.index.check(w.conn, subjects, permission, obj, BINDINGS)
    ref = reference_check(w.conn, w.model, subjects, permission, obj, BINDINGS, entities_ancestors)
    assert got.allowed == ref, f"index {got} != reference {ref} for {subjects} {permission} {obj}"
    return got.allowed


def assert_matches_reference(w: World) -> None:
    rows = {tuple(r) for r in w.conn.execute(select(access_closure)).all()}
    assert rows == reference_holds(w.conn, w.model, entities_ancestors)


def studio(w: World) -> None:
    """proj > ep1 > sh1 > t1, proj > ep2 > sh2."""
    w.create("proj")
    w.create("ep1", "proj", "episode")
    w.create("ep2", "proj", "episode")
    w.create("sh1", "ep1", "shot")
    w.create("sh2", "ep2", "shot")
    w.create("t1", "sh1", "task")


def test_viewer_of_a_project_sees_its_shots(world):
    studio(world)
    world.grant("entity:proj", "viewer", ALICE)
    for e in ("proj", "ep1", "ep2", "sh1", "sh2", "t1"):
        assert allowed(world, ALICE, "tasks:read", f"entity:{e}")
        assert not allowed(world, ALICE, "tasks:write", f"entity:{e}")
    assert not allowed(world, BOB, "tasks:read", "entity:sh1")
    assert_matches_reference(world)


def test_editor_of_an_episode_cannot_edit_a_sibling_episode(world):
    studio(world)
    world.grant("entity:ep1", "editor", BOB)
    assert allowed(world, BOB, "tasks:write", "entity:ep1")
    assert allowed(world, BOB, "tasks:write", "entity:sh1")
    assert allowed(world, BOB, "tasks:read", "entity:t1")
    assert not allowed(world, BOB, "tasks:write", "entity:ep2")
    assert not allowed(world, BOB, "tasks:read", "entity:sh2")
    assert not allowed(world, BOB, "tasks:write", "entity:proj")
    d = world.index.check(world.conn, [BOB], "tasks:write", "entity:ep2", BINDINGS)
    assert not d and "tasks:write is needed on entity:ep2" in d.reason and "editor" in d.reason
    assert_matches_reference(world)


def test_includes_chain_and_owner_does_not_inherit_as_owner(world):
    studio(world)
    world.grant("entity:proj", "owner", CAROL)
    # owner -> manager -> editor -> contributor -> viewer, inherited as manager.
    assert allowed(world, CAROL, "tasks:own", "entity:proj")
    assert not allowed(world, CAROL, "tasks:own", "entity:ep1")
    assert allowed(world, CAROL, "tasks:write", "entity:t1")
    assert allowed(world, CAROL, "tasks:read", "entity:sh2")
    holders = world.index.who(world.conn, "entity:sh1")
    assert [(h.subject, h.relation, h.inherited_from) for h in holders] == [(CAROL, "owner", "entity:proj")]
    assert holders[0].relations == ["contributor", "editor", "manager", "viewer"]
    assert_matches_reference(world)


def test_group_nesting(world):
    studio(world)
    world.grant("group:comp", "member", "group:leads#member")
    world.grant("group:leads", "member", ALICE)
    world.grant("entity:ep1", "contributor", "group:comp#member")
    assert world.index.subject_sets(world.conn, [ALICE]) == {ALICE, "group:leads#member", "group:comp#member"}
    assert allowed(world, ALICE, "tasks:read", "entity:sh1")
    assert not allowed(world, ALICE, "tasks:read", "entity:sh2")
    # The closure holds the group, never its members.
    users = world.conn.execute(select(func.count()).where(access_closure.c.subject_set == ALICE)).scalar()
    assert users == 1  # only group:leads#member@alice
    world.revoke("group:leads", "member", ALICE)
    assert not allowed(world, ALICE, "tasks:read", "entity:sh1")
    assert_matches_reference(world)


def test_entity_userset_subject(world):
    studio(world)
    world.grant("entity:ep1", "editor", BOB)
    world.grant("entity:ep2", "viewer", "entity:ep1#editor")  # ep1's editors view ep2
    assert allowed(world, BOB, "tasks:read", "entity:sh2")
    world.move("sh1", "ep2")  # nothing changes for bob on sh2
    assert allowed(world, BOB, "tasks:read", "entity:sh2")
    world.revoke("entity:ep1", "editor", BOB)
    assert not allowed(world, BOB, "tasks:read", "entity:sh2")
    assert_matches_reference(world)


def test_moved_recomputes_the_subtree(world):
    studio(world)
    world.grant("entity:ep1", "viewer", ALICE)
    world.grant("entity:ep2", "editor", BOB)
    assert allowed(world, ALICE, "tasks:read", "entity:t1")
    world.move("sh1", "ep2")
    assert not allowed(world, ALICE, "tasks:read", "entity:sh1")
    assert not allowed(world, ALICE, "tasks:read", "entity:t1")
    assert allowed(world, BOB, "tasks:write", "entity:t1")
    world.move("sh1", None)  # to the root
    assert not allowed(world, BOB, "tasks:write", "entity:t1")
    assert_matches_reference(world)


def test_created_inherits_from_its_parent(world):
    studio(world)
    world.grant("entity:ep2", "editor", "group:ep2team#member")
    world.grant("group:ep2team", "member", BOB)
    world.create("sh3", "ep2", "shot")
    world.create("t3", "sh3", "task")
    assert allowed(world, BOB, "tasks:write", "entity:t3")
    # A tuple written before its entity exists applies once the entity is created.
    world.grant("entity:later", "viewer", CAROL)
    assert not allowed(world, CAROL, "tasks:read", "entity:later")
    world.create("later", "ep1", "shot")
    assert allowed(world, CAROL, "tasks:read", "entity:later")
    assert_matches_reference(world)


def test_org_admin_has_every_permission_everywhere(world):
    studio(world)
    world.grant("org:self", "admin", "group:admins#member")
    world.grant("group:admins", "member", ALICE)
    assert allowed(world, ALICE, "tasks:write", "entity:t1")
    assert allowed(world, ALICE, "tickets:anything", "entity:sh2")  # even an unbound permission
    d = world.index.check(world.conn, [ALICE], "tasks:write", "entity:t1", BINDINGS)
    assert d.relation == "admin" and "org admin" in d.reason
    assert world.index.is_admin(world.conn, world.index.subject_sets(world.conn, [ALICE]))
    assert not allowed(world, BOB, "tasks:write", "entity:t1")


def test_every_member(world):
    world.grant("org:self", "member", "*")
    assert allowed(world, [BOB, "*"], "tasks:read", "org:self")
    assert not allowed(world, [BOB], "tasks:read", "org:self")


def test_visible_is_a_subquery(world):
    studio(world)
    world.grant("entity:ep1", "viewer", "group:g#member")
    world.grant("group:g", "member", ALICE)
    sets = world.index.subject_sets(world.conn, [ALICE])
    vis = world.index.visible("entity", "tasks:read", sets, BINDINGS)
    ids = world.conn.execute(select(entities_tree.c.id).where(entities_tree.c.id.in_(vis))).scalars().all()
    assert sorted(ids) == ["ep1", "sh1", "t1"]
    world.grant("org:self", "admin", ALICE)
    sets = world.index.subject_sets(world.conn, [ALICE])
    vis = world.index.visible("entity", "tasks:read", sets, BINDINGS)
    ids = world.conn.execute(select(entities_tree.c.id).where(entities_tree.c.id.in_(vis))).scalars().all()
    assert len(ids) == 6


def test_a_binding_may_name_an_org_relation_for_every_object_of_a_type(world):
    """``{"secret": ["user", "org:self#reactor_host"]}``: a holder of org:self#reactor_host has
    the permission on every secret, in the check, both visible forms and the reference."""
    from tgzr.orgs.org.access.reference import reference_visible

    bindings = Bindings({"secrets:reveal": {"secret": ["user", "org:self#reactor_host"]}})
    assert bindings.relations_for("secrets:reveal", "secret") == ("user",)
    assert bindings.org_relations_for("secrets:reveal", "secret") == ("reactor_host",)
    bindings.validate(world.model)
    world.grant("secret:s1", "user", BOB)
    world.grant("secret:s2", "user", CAROL)
    world.grant("org:self", "reactor_host", "group:hosts#member")
    world.grant("group:hosts", "member", ALICE)

    def check(subject: str, obj: str) -> bool:
        got = world.index.check(world.conn, [subject], "secrets:reveal", obj, bindings)
        ref = reference_check(world.conn, world.model, [subject], "secrets:reveal", obj, bindings, entities_ancestors)
        assert got.allowed == ref, (subject, obj, got)
        return got.allowed

    assert check(ALICE, "secret:s1") and check(ALICE, "secret:s2")
    assert check(BOB, "secret:s1") and not check(BOB, "secret:s2")
    assert world.index.check(world.conn, [ALICE], "secrets:reveal", "secret:s1", bindings).reason.endswith(
        "holds reactor_host on org:self"
    )
    refused = world.index.check(world.conn, [CAROL], "secrets:reveal", "secret:s1", bindings).reason
    assert refused.endswith("granted by user on secret or reactor_host on org:self")
    secret = world.conn.execute(select(access_closure.c.object_id).where(access_closure.c.object_type == "secret"))
    assert sorted(set(secret.scalars())) == ["s1", "s2"]
    for who, expected in ((ALICE, {"s1", "s2"}), (BOB, {"s1"})):
        sets = world.index.subject_sets(world.conn, [who])
        ref = reference_visible(
            world.conn, world.model, "secret", "secrets:reveal", [who], bindings, entities_ancestors
        )
        assert ref == expected
        for admin in (None, False):
            vis = world.index.visible("secret", "secrets:reveal", sets, bindings, admin=admin)
            assert set(world.conn.execute(select(vis.subquery().c[0])).scalars()) == expected, (who, admin)
            col = access_closure.c.object_id
            flt = world.index.visible_filter(col, "secret", "secrets:reveal", sets, bindings, admin=admin)
            rows = world.conn.execute(select(col).where(access_closure.c.object_type == "secret", flt)).scalars()
            assert set(rows) == expected, (who, admin)


def test_a_binding_names_org_relations_only_on_other_types_and_only_existing_ones(world):
    from tgzr.orgs.org.access import AccessModelError

    with pytest.raises(AccessModelError, match="without 'org:self#'"):
        Bindings({"x:y": {"org": ["org:self#admin"]}}).validate(world.model)
    with pytest.raises(AccessModelError, match="org has no relation 'nope'"):
        Bindings({"x:y": {"secret": ["org:self#nope"]}}).validate(world.model)


def test_binding_override(world):
    studio(world)
    world.grant("entity:proj", "viewer", ALICE)
    world.set_binding("tasks:write", {"entity": ["viewer"]})
    b = world.index.bindings(world.conn, {"tasks:write": {"entity": "editor"}})
    assert b.relations_for("tasks:write", "entity") == ("viewer",)
    assert world.index.check(world.conn, [ALICE], "tasks:write", "entity:t1", b).allowed


def test_subject_sets_cache_follows_the_position(world):
    world.grant("group:g", "member", ALICE)
    assert "group:g#member" in world.index.subject_sets(world.conn, [ALICE])
    world.revoke("group:g", "member", ALICE)
    assert world.index.subject_sets(world.conn, [ALICE]) == {ALICE}


def test_idempotent_events_and_reset(world):
    studio(world)
    world.grant("entity:proj", "viewer", ALICE)
    world.grant("entity:proj", "viewer", ALICE)
    world.revoke("entity:ep1", "viewer", ALICE)  # never written: nothing happens
    assert allowed(world, ALICE, "tasks:read", "entity:t1")
    assert_matches_reference(world)
    world.projection.reset(world.conn)
    for t in access_md.sorted_tables:
        assert world.conn.execute(select(func.count()).select_from(t)).scalar() == 0
    assert world.conn.execute(select(func.count()).select_from(access_memberships)).scalar() == 0


def test_recompute_all_equals_incremental(world):
    studio(world)
    world.grant("entity:proj", "owner", ALICE)
    world.grant("entity:ep1", "viewer", "group:g#member")
    world.grant("group:g", "member", "entity:ep2#editor")
    world.grant("entity:ep2", "editor", BOB)
    before = {tuple(r) for r in world.conn.execute(select(access_closure)).all()}
    members = {tuple(r) for r in world.conn.execute(select(access_memberships)).all()}
    world.projection.closure.recompute_all(world.conn)
    assert {tuple(r) for r in world.conn.execute(select(access_closure)).all()} == before
    assert {tuple(r) for r in world.conn.execute(select(access_memberships)).all()} == members
    assert allowed(world, BOB, "tasks:read", "entity:sh1")


def test_principal_access_caches_sets_and_admin_per_position(world):
    world.grant("group:admins", "member", ALICE)
    pos = world.index.position(world.conn)
    sets, admin = world.index.principal_access(world.conn, [ALICE], pos)
    assert "group:admins#member" in sets and admin is False
    world.grant("org:self", "admin", "group:admins#member")
    # Same position: the cached answer (the caller's position decides what is fresh).
    assert world.index.principal_access(world.conn, [ALICE], pos)[1] is False
    assert world.index.principal_access(world.conn, [ALICE], world.index.position(world.conn))[1] is True
    # subject_sets alone does not compute the admin flag.
    assert world.index.subject_sets(world.conn, [BOB], pos) == {BOB}
    assert world.index._cache[frozenset([BOB])][2] is None
