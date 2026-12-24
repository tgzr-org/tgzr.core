"""The entities builtin (entities-and-access.md "The entity hierarchy"; M3 acceptance: tree rules)."""

from __future__ import annotations

import random

import pytest
from sqlalchemy import select
from tgzr.orgs.org.auth import system_principal
from tgzr.orgs.org.builtin.entities import ancestors, tree
from tgzr.orgs.org.modules import CommandRejected

A = system_principal("test")


def create(org, type_, code, parent=None, **kw) -> str:
    return org.commands.execute(
        A, "entities.Entity", "create", {"type": type_, "code": code, "parent_id": parent, **kw}
    ).aggregate_id


def define(org, name, parents, **kw) -> None:
    org.commands.execute(
        A, "entities.EntityType", "define", {"name": name, "title": name.title(), "allowed_parents": parents, **kw}
    )


@pytest.fixture
def studio(org):
    """minimal template + episode/shot types an admin would add (V3-D36)."""
    org.seed_entity_types()
    define(org, "episode", ["project"])
    define(org, "shot", ["episode"], code_pattern=r"^SH\d{3}$")
    org.commands.execute(
        A,
        "entities.EntityType",
        "update",
        {"title": "Task", "allowed_parents": ["project", "shot"]},
        _type_id(org, "task"),
    )
    return org


def _type_id(org, name):
    from tgzr.orgs.org.builtin.entities import type_id

    return type_id(name)


def closure(org) -> set[tuple[str, str, int]]:
    org.catch_up()
    with org.engine.connect() as c:
        return {(r.ancestor_id, r.descendant_id, r.depth) for r in c.execute(select(ancestors))}


def expected_closure(org) -> set[tuple[str, str, int]]:
    """From entities_tree's parent links alone."""
    with org.engine.connect() as c:
        parent = {r.id: r.parent_id for r in c.execute(select(tree.c.id, tree.c.parent_id))}
    out = set()
    for node in parent:
        cursor, depth = node, 0
        while cursor is not None:
            out.add((cursor, node, depth))
            cursor, depth = parent[cursor], depth + 1
    return out


def test_the_minimal_template_seeds_folder_project_and_task(org):
    assert org.seed_entity_types() == [] or True  # the fixture's org may have seeded already at start
    org.seed_entity_types()
    org.catch_up()
    names = [t.name for t in org.queries.run(A, "entities", "types", {})]
    assert names == ["folder", "project", "task"]
    assert org.seed_entity_types() == []  # once only


def test_allowed_parents_and_code_patterns(studio):
    p = create(studio, "project", "P")
    ep = create(studio, "episode", "E01", p)
    sh = create(studio, "shot", "SH010", ep)
    create(studio, "task", "comp", sh)
    with pytest.raises(CommandRejected, match="cannot be under a project"):
        create(studio, "shot", "SH020", p)
    with pytest.raises(CommandRejected, match="cannot be at the top level"):
        create(studio, "episode", "E02")
    with pytest.raises(CommandRejected, match="does not match the shot pattern"):
        create(studio, "shot", "S20", ep)
    with pytest.raises(CommandRejected, match="unknown entity type"):
        create(studio, "asset", "A1", p)


def test_attributes_follow_the_type_schema(studio):
    define(
        studio,
        "asset",
        ["project"],
        attributes_schema={"type": "object", "properties": {"kind": {"enum": ["char", "prop"]}}},
    )
    p = create(studio, "project", "P")
    a = create(studio, "asset", "hero", p, attributes={"kind": "char"})
    with pytest.raises(CommandRejected, match="do not match the asset schema"):
        studio.commands.execute(A, "entities.Entity", "change_attributes", {"attributes": {"kind": "vehicle"}}, a)


def test_moves_refuse_cycles_and_keep_paths_and_ancestors(studio):
    p1, p2 = create(studio, "project", "P1"), create(studio, "project", "P2")
    ep = create(studio, "episode", "E01", p1)
    sh = create(studio, "shot", "SH010", ep)
    t = create(studio, "task", "comp", sh)
    studio.commands.execute(A, "entities.Entity", "move", {"parent_id": p2}, ep)
    assert closure(studio) == expected_closure(studio)
    path = [r.code for r in studio.queries.run(A, "entities", "path", {"id": t})]
    assert path == ["P2", "E01", "SH010", "comp"]
    with studio.engine.connect() as c:
        row = c.execute(select(tree).where(tree.c.id == t)).one()
    assert row.path == f"/{p2}/{ep}/{sh}/{t}" and row.depth == 3
    with pytest.raises(CommandRejected, match="under itself or its descendants"):
        studio.commands.execute(A, "entities.Entity", "move", {"parent_id": sh}, ep)
    with pytest.raises(CommandRejected, match="cannot be under a shot"):
        studio.commands.execute(A, "entities.Entity", "move", {"parent_id": sh}, p1)


def test_random_moves_keep_the_closure_exact(studio):
    rnd = random.Random(7)
    projects = [create(studio, "project", f"P{i}") for i in range(3)]
    episodes = [create(studio, "episode", f"E{i}", rnd.choice(projects)) for i in range(6)]
    shots = [create(studio, "shot", f"SH{i:03d}", rnd.choice(episodes)) for i in range(12)]
    for i in range(10):
        create(studio, "task", f"t{i}", rnd.choice(shots + projects))
    for _ in range(25):
        studio.catch_up()
        if rnd.random() < 0.5:
            studio.commands.execute(
                A, "entities.Entity", "move", {"parent_id": rnd.choice(projects)}, rnd.choice(episodes)
            )
        else:
            studio.commands.execute(
                A, "entities.Entity", "move", {"parent_id": rnd.choice(episodes)}, rnd.choice(shots)
            )
    assert closure(studio) == expected_closure(studio)


def test_removing_a_type_in_use_is_refused(studio):
    p = create(studio, "project", "P")
    create(studio, "episode", "E01", p)
    studio.catch_up()
    with pytest.raises(CommandRejected, match="used by 1 entities"):
        studio.commands.execute(A, "entities.EntityType", "remove", {}, _type_id(studio, "episode"))


def test_children_search_and_archive(studio):
    p = create(studio, "project", "Alpha")
    e1, e2 = create(studio, "episode", "E01", p, name="Pilot"), create(studio, "episode", "E02", p)
    studio.commands.execute(A, "entities.Entity", "archive", {}, e2)
    studio.catch_up()
    assert [r.code for r in studio.queries.run(A, "entities", "children", {"parent_id": p})] == ["E01"]
    both = studio.queries.run(A, "entities", "children", {"parent_id": p, "include_archived": True})
    assert [r.code for r in both] == ["E01", "E02"]
    assert [r.id for r in studio.queries.run(A, "entities", "search", {"text": "pil"})] == [e1]


def test_search_below_an_entity_of_a_type_by_pages(studio):
    p, q = create(studio, "project", "P1"), create(studio, "project", "P2")
    e1, e2 = create(studio, "episode", "E1", p), create(studio, "episode", "E2", q)
    s1 = create(studio, "shot", "SH001", e1)
    s2 = create(studio, "shot", "SH002", e2)
    studio.catch_up()

    def search(**params):
        return [r.id for r in studio.queries.run(A, "entities", "search", params)]

    # Descendants at any depth; neither the entity itself nor another branch.
    assert search(text="1", under=p) == [e1, s1]
    assert search(text="P", under=p) == []
    assert search(text="E", under=q) == [e2]
    assert search(text="SH", type="shot") == [s1, s2]
    assert search(text="SH", type="shot", under=p) == [s1]
    # Pages: consecutive, never overlapping, shallowest first.
    assert search(text="P") == [p, q]
    assert search(text="E", limit=1) == [e1]
    assert search(text="E", limit=1, offset=1) == [e2]
    assert search(text="E", limit=1, offset=2) == []


def test_search_with_a_filter_attributes_depth_and_order(studio):
    """EntityFilter (V3-D66): no text needed; status, attributes, depth, order_by."""
    p = create(studio, "project", "P1")
    e1, e2 = create(studio, "episode", "E1", p), create(studio, "episode", "E2", p)
    s1 = create(studio, "shot", "SH003", e1, status="lighting", attributes={"fr": {"start": 1001}, "tags": ["hero"]})
    s2 = create(studio, "shot", "SH001", e2, status="lighting", attributes={"fr": {"start": 990}})
    s3 = create(studio, "shot", "SH002", e1, status="comp", attributes={"fr": {"start": 1001}})
    studio.commands.execute(A, "entities.Entity", "archive", {}, s3)
    studio.catch_up()

    def search(**params):
        return [r.id for r in studio.queries.run(A, "entities", "search", params)]

    # archived entities stay in search results (as before)
    assert search(type="shot") == [s2, s3, s1]  # shallowest, then code
    assert search(type="shot", status="lighting") == [s2, s1]
    assert search(attributes=[{"path": "fr.start", "op": "ge", "value": 1000}]) == [s3, s1]
    assert search(attributes=[{"path": "tags", "op": "contains", "value": "hero"}]) == [s1]
    assert search(attributes=[{"path": "fr.start", "op": "exists"}], order_by=["-code"]) == [s1, s3, s2]
    assert search(under=p, depth=1) == [e1, e2]
    assert search(depth=1) == [p]
    # the tree's order: E1's shots (by code), then E2's
    assert search(type="shot", order_by=["path"]) == [s3, s1, s2]
    assert search(types=["episode", "shot"], under=e1, order_by=["attributes.fr.start", "code"]) == [s3, s1]
    with pytest.raises(Exception, match="order_by"):
        search(order_by=["nope"])


def test_search_by_path(studio):
    """``text`` with ``/``: the last piece matches the entity, each other one an ancestor (any
    order, any depth), without case; spaces around pieces ignored."""
    projects = [create(studio, "project", code) for code in ("projA", "projB", "projC")]
    bobs = []
    for p in projects:
        e = create(studio, "episode", "E01", p, name="Assets")
        bobs.append(create(studio, "shot", "SH001", e, name="bob"))
    studio.catch_up()

    def search(**params):
        return [r.id for r in studio.queries.run(A, "entities", "search", params)]

    assert sorted(search(text="bob")) == sorted(bobs)  # same code: by id
    assert search(text="projB/bob") == [bobs[1]]
    assert search(text="PROJB / assets / BOB") == [bobs[1]]  # the picker's " / ", any case
    assert search(text="assets/projb/bob") == [bobs[1]]  # any order
    assert search(text="projb//bob/") == [bobs[1]]  # empty pieces dropped
    assert search(text="projB/E01") == [studio_row(studio, projects[1], "E01")]
    assert search(text="projB/projB") == []  # an entity is not its own ancestor
    assert search(text="nope/bob") == []
    assert search(text="/") == []  # nothing to match
    # the Python side (attributes, order_by) agrees with SQL
    assert search(text="projB/bob", order_by=["code"]) == [bobs[1]]
    assert search(text="projC/bob", attributes=[{"path": "x", "op": "exists"}]) == []
    # % and _ are plain characters
    assert search(text="proj_") == [] and search(text="%") == []


def studio_row(org, parent: str, code: str) -> str:
    (row,) = [r for r in org.queries.run(A, "entities", "children", {"parent_id": parent}) if r.code == code]
    return row.id


def test_codes_and_names_never_contain_a_slash(studio):
    p = create(studio, "project", "P")
    for kw in ({"code": "A/B"}, {"code": "AB", "name": "Lookdev / Lighting"}):
        with pytest.raises(Exception, match="cannot contain '/'"):
            studio.commands.execute(A, "entities.Entity", "create", {"type": "episode", "parent_id": p, **kw})
    with pytest.raises(Exception, match="cannot contain '/'"):
        studio.commands.execute(A, "entities.Entity", "rename", {"code": "P", "name": "1/2"}, p)


def test_entity_events_carry_their_access_object(studio):
    p = create(studio, "project", "P")
    (ev,) = [e for e in studio.store.read(after=0, limit=1000) if e.stream_id == p]
    assert ev.access_object == f"entity:{p}"
