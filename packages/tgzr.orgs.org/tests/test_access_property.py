"""Property test (M3 acceptance): the closure index equals the recursive-CTE
reference on randomized trees and tuples, 1,000 cases per database (the slow
job; the fast suite runs the first 200; ``AC_CASES`` overrides both).

A seeded random loop (no extra dependency): each case runs a random sequence
of entity creations and moves, grants and revokes through the closure
projection, then compares at the middle and at the end:

- every closure row with the reference's ``holds``;
- every user's subject sets (some with linked-org roles, plus a link principal) with the reference's (restricted to the usersets
  the index keeps: non-tree objects' and entity usersets used as subjects);
- ``check`` on random (permission, object) pairs, and ``visible`` per user.

A failure prints the seed: rerun one case with ``AC_SEED=<seed>``.
"""

from __future__ import annotations

import os
import random

import pytest
from ac_access import World, clear_all, create_all, entities_ancestors, entities_tree, is_descendant
from sqlalchemy import select
from tgzr.orgs.org.access import BUILTIN_MODEL, AccessModelError, Bindings, make_tuple
from tgzr.orgs.org.access.closure import access_closure, access_tuples
from tgzr.orgs.org.access.reference import (
    reference_check,
    reference_holds,
    reference_subject_sets,
    reference_visible,
)

CASES_OVERRIDE = os.environ.get("AC_CASES")
USERS = [f"user:https://id.example.net|u{i}" for i in range(4)]
SERVICE = "service:farm"
GROUPS = ["g0", "g1", "g2"]
# Cross-org subjects (M7): a link principal and linked-org roles (derived members).
LINK = "org:link:L1"
LINK_ROLES = ["org:link:L1#compositors", "org:link:L2#production"]
ENTITY_RELATIONS = BUILTIN_MODEL.relations_of("entity")

BINDINGS = Bindings(
    {
        **{f"t:{r}": {"entity": r} for r in ENTITY_RELATIONS},
        "t:member": {"org": "member", "group": "member"},
        "t:mixed": {"entity": ["owner", "viewer"], "org": "reactor"},
    }
)
PERMISSIONS = BINDINGS.permissions()


def _random_subject(rng: random.Random, entities: list[str]) -> str:
    roll = rng.random()
    if roll < 0.45:
        return rng.choice(USERS)
    if roll < 0.7:
        return f"group:{rng.choice(GROUPS)}#member"
    if roll < 0.8 and entities:
        return f"entity:{rng.choice(entities)}#{rng.choice(ENTITY_RELATIONS)}"
    if roll < 0.85:
        return "org:self#member" if rng.random() < 0.5 else "org:self#admin"
    if roll < 0.9:
        return SERVICE
    if roll < 0.93:
        return LINK
    if roll < 0.97:
        return rng.choice(LINK_ROLES)
    return "*"


def _random_tuple(rng: random.Random, entities: list[str]) -> tuple[str, str, str] | None:
    roll = rng.random()
    if roll < 0.7 and entities:
        obj = f"entity:{rng.choice(entities) if rng.random() < 0.95 else 'ghost'}"
        rel = rng.choice(ENTITY_RELATIONS)
    elif roll < 0.93:
        obj, rel = f"group:{rng.choice(GROUPS)}", "member"
    else:
        obj = "org:self"
        rel = rng.choice(["member", "member", "admin", "reactor"])
    subject = _random_subject(rng, entities)
    try:
        BUILTIN_MODEL.validate_tuple(make_tuple(obj, rel, subject))
    except AccessModelError:
        return None
    return obj, rel, subject


def _step(rng: random.Random, w: World, entities: list[str], written: list[tuple[str, str, str]]) -> None:
    roll = rng.random()
    if roll < 0.3 or not entities:
        eid = f"e{len(entities)}"
        parent = rng.choice(entities) if entities and rng.random() < 0.8 else None
        w.create(eid, parent, "shot")
        entities.append(eid)
    elif roll < 0.42:
        eid = rng.choice(entities)
        options = [e for e in entities if not is_descendant(w.conn, eid, e)]
        new_parent = rng.choice(options) if options and rng.random() < 0.85 else None
        w.move(eid, new_parent)
    elif roll < 0.85:
        t = _random_tuple(rng, entities)
        if t is not None:
            w.grant(*t)
            written.append(t)
    else:
        if written and rng.random() < 0.85:
            t = written.pop(rng.randrange(len(written)))
        else:
            t = _random_tuple(rng, entities)
        if t is not None:
            w.revoke(*t)


def _compare(rng: random.Random, w: World, entities: list[str], seed: int) -> None:
    conn, model = w.conn, w.model
    rows = {tuple(r) for r in conn.execute(select(access_closure)).all()}
    holds = reference_holds(conn, model, entities_ancestors)
    assert rows == holds, f"seed {seed}: closure differs: extra {rows - holds}, missing {holds - rows}"

    referenced = set(conn.execute(select(access_tuples.c.subject).where(access_tuples.c.us_type == "entity")).scalars())
    for user in rng.sample([*USERS, SERVICE, LINK], 3):
        if user in (SERVICE, LINK):
            principal = [user]
        else:  # some users are derived members of a linked org's group
            principal = [user, "*", *LINK_ROLES[: USERS.index(user) % 3]]
        got = w.index.subject_sets(conn, principal)
        full = reference_subject_sets(conn, model, principal, entities_ancestors)
        ref = {s for s in full if not s.startswith("entity:") or s in referenced}
        assert got == ref, f"seed {seed}: subject sets of {user}: index {sorted(got)} != reference {sorted(ref)}"
        for perm in rng.sample(PERMISSIONS, 2):
            vis = w.index.visible("entity", perm, got, BINDINGS)
            ids = set(conn.execute(select(entities_tree.c.id).where(entities_tree.c.id.in_(vis))).scalars())
            expected = reference_visible(
                conn, model, "entity", perm, principal, BINDINGS, entities_ancestors, holds=holds, sets=full
            )
            assert ids == expected, f"seed {seed}: visible({perm}) for {user}: {sorted(ids)} != {sorted(expected)}"

    objects = [f"entity:{e}" for e in entities] + [f"group:{g}" for g in GROUPS] + ["org:self", "entity:ghost"]
    for _ in range(6):
        user = rng.choice(USERS)
        perm, obj = rng.choice(PERMISSIONS), rng.choice(objects)
        got = w.index.check(conn, [user, "*"], perm, obj, BINDINGS).allowed
        ref = reference_check(conn, model, [user, "*"], perm, obj, BINDINGS, entities_ancestors)
        assert got == ref, f"seed {seed}: check({user}, {perm}, {obj}): index {got} != reference {ref}"


def run_case(w: World, seed: int) -> None:
    rng = random.Random(seed)
    entities: list[str] = []
    written: list[tuple[str, str, str]] = []
    steps = rng.randint(5, 40)
    for i in range(steps):
        _step(rng, w, entities, written)
        if i == steps // 2:
            _compare(rng, w, entities, seed)
    _compare(rng, w, entities, seed)


@pytest.fixture
def world(engine):
    with engine.begin() as conn:
        create_all(conn)
        yield World(conn)


@pytest.mark.parametrize(
    "cases",
    [pytest.param(200, id="200-cases"), pytest.param(1000, id="1000-cases", marks=pytest.mark.slow)],
)
def test_closure_index_equals_the_reference(world, cases):
    """200 cases in the fast suite, the full 1,000 in the slow job (both databases)."""
    only = os.environ.get("AC_SEED")
    seeds = [int(only)] if only else range(int(CASES_OVERRIDE or cases))
    for seed in seeds:
        clear_all(world.conn)
        world.index.clear_cache()
        run_case(world, seed)
