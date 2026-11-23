"""Performance of the closure index on SQLite (M3 acceptance, recorded):
a check under 2 ms and ``visible()`` on 100,000 entities under 50 ms.

The studio: 10 projects x 10 sequences x 10 shots x 100 tasks (101,110
entities), 500 users in 20 groups, about 300 tuples. Run with ``-s`` to see
the numbers.
"""

from __future__ import annotations

import random
import statistics
import time

import pytest
from ac_access import World, create_all, entities_ancestors, entities_tree, tree_move
from sqlalchemy import create_engine, func, insert, select
from tgzr.orgs.org.access import Bindings
from tgzr.orgs.org.access.closure import access_closure

pytestmark = pytest.mark.slow

BINDINGS = Bindings(
    {
        "tasks:read": {"entity": "viewer", "org": "member"},
        "tasks:write": {"entity": "editor", "org": "admin"},
    }
)
USERS = [f"user:https://id.example.net|u{i}" for i in range(500)]


def _build_tree(conn) -> list[str]:
    """Bulk-load the tree tables (what the entities projection would hold)."""
    tree_rows: list[dict] = []
    anc_rows: list[dict] = []
    tasks: list[str] = []

    def add(eid: str, type_: str, chain: list[str]) -> None:
        tree_rows.append(
            {
                "id": eid,
                "type": type_,
                "parent_id": chain[-1] if chain else None,
                "path": "/".join(["", *chain, eid]),
                "depth": len(chain),
            }
        )
        anc_rows.append({"ancestor_id": eid, "descendant_id": eid, "depth": 0})
        for d, anc in enumerate(reversed(chain), start=1):
            anc_rows.append({"ancestor_id": anc, "descendant_id": eid, "depth": d})

    for p in range(10):
        pid = f"p{p}"
        add(pid, "project", [])
        for s in range(10):
            sid = f"{pid}s{s}"
            add(sid, "sequence", [pid])
            for h in range(10):
                hid = f"{sid}h{h}"
                add(hid, "shot", [pid, sid])
                for t in range(100):
                    tid = f"{hid}t{t}"
                    add(tid, "task", [pid, sid, hid])
                    tasks.append(tid)
    conn.execute(insert(entities_tree), tree_rows)
    conn.execute(insert(entities_ancestors), anc_rows)
    return tasks


def _ms(seconds: float) -> str:
    return f"{seconds * 1000:.3f} ms"


def test_check_and_visible_at_studio_scale(tmp_path):
    rng = random.Random(7)
    engine = create_engine(f"sqlite:///{tmp_path / 'perf.sqlite'}")
    with engine.begin() as conn:
        create_all(conn)
        t0 = time.perf_counter()
        tasks = _build_tree(conn)
        print(f"\ntree: {len(tasks) + 1110} entities loaded in {_ms(time.perf_counter() - t0)}")
    with engine.begin() as conn:
        w = World(conn)
        for i, user in enumerate(USERS):
            w.grant(f"group:g{i % 20}", "member", user)
        w.grant("org:self", "admin", "group:admins#member")
        w.grant("group:admins", "member", USERS[0])
        t0 = time.perf_counter()
        for p in range(10):
            w.grant(f"entity:p{p}", "viewer", f"group:g{p}#member")
            w.grant(f"entity:p{p}", "viewer", f"group:g{p + 10}#member")
        print(f"20 project viewer tuples (10,111 entities each): {_ms((time.perf_counter() - t0) / 20)} per tuple")
        t0 = time.perf_counter()
        w.grant("entity:p0", "editor", "group:g19#member")
        print(f"one project editor tuple (3 relations x 10,111 entities): {_ms(time.perf_counter() - t0)}")
        for _ in range(250):
            w.grant(f"entity:p{rng.randrange(10)}s{rng.randrange(10)}h{rng.randrange(10)}", "editor", rng.choice(USERS))
    with engine.begin() as conn:
        w = World(conn)
        tree_move(conn, "p1s1", "p2")  # the entities projection's part, not measured
        t0 = time.perf_counter()
        w.projection.closure.entity_moved(conn, "p1s1")
        print(f"closure update for a moved sequence (1,011 entities): {_ms(time.perf_counter() - t0)}")
        rows = conn.execute(select(func.count()).select_from(access_closure)).scalar()
        print(f"closure rows: {rows}")

    with engine.connect() as conn:
        w = World(conn)
        # check: cold (subject sets computed) and warm (cached for this position).
        cold: list[float] = []
        warm: list[float] = []
        allowed = 0
        for _ in range(1000):
            user, task = rng.choice(USERS[1:]), rng.choice(tasks)
            perm = rng.choice(["tasks:read", "tasks:write"])
            w.index.clear_cache()
            t0 = time.perf_counter()
            w.index.check(conn, [user, "*"], perm, f"entity:{task}", BINDINGS)
            cold.append(time.perf_counter() - t0)
            t0 = time.perf_counter()
            d = w.index.check(conn, [user, "*"], perm, f"entity:{task}", BINDINGS)
            warm.append(time.perf_counter() - t0)
            allowed += d.allowed
        warm_p95 = statistics.quantiles(warm, n=20)[-1]
        print(
            f"check: warm median {_ms(statistics.median(warm))}, mean {_ms(statistics.mean(warm))}, p95 {_ms(warm_p95)}; "
            f"cold mean {_ms(statistics.mean(cold))} ({allowed}/1000 allowed)"
        )

        one_sets = w.index.subject_sets(conn, [USERS[1], "*"])
        # A principal in every project's viewer group sees all 101,110 entities.
        all_sets = set(one_sets) | {f"group:g{p}#member" for p in range(10)}

        def best_of(label: str, fn) -> float:
            best, out = float("inf"), None
            for _ in range(5):
                t0 = time.perf_counter()
                out = fn()
                best = min(best, time.perf_counter() - t0)
            print(f"{label}: {out} in {_ms(best)}")
            return best

        def ids(sets, admin):
            vis = w.index.visible("entity", "tasks:read", sets, BINDINGS, admin=admin).subquery()
            return conn.execute(select(func.count()).select_from(vis)).scalar_one()

        def filtered(sets, admin, *where):
            vis = w.index.visible("entity", "tasks:read", sets, BINDINGS, admin=admin)
            q = select(func.count()).select_from(entities_tree).where(entities_tree.c.id.in_(vis), *where)
            return conn.execute(q).scalar_one()

        # visible() itself: the visible ids, read from the closure index.
        best_of("visible ids, one project (admin=False)", lambda: ids(one_sets, False))
        v_all = best_of("visible ids, all 10 projects (admin=False)", lambda: ids(all_sets, False))
        v_any = best_of("visible ids, all 10 projects (admin=None: UNION form)", lambda: ids(all_sets, None))
        best_of(
            "is_admin + subject sets (cached)", lambda: w.index.is_admin(conn, w.index.subject_sets(conn, [USERS[0]]))
        )
        # Typical filtered queries on the 100,000-row tree.
        shot = entities_tree.c.parent_id == "p3s3h3"
        best_of("children of a shot, filtered (100 rows)", lambda: filtered(all_sets, False, shot))
        best_of(
            "all tasks of a project, filtered", lambda: filtered(one_sets, False, entities_tree.c.path.like("/p1/%"))
        )

        def narrow(sets, *where):
            pred = w.index.visible_filter(entities_tree.c.id, "entity", "tasks:read", sets, BINDINGS, admin=False)
            q = select(func.count()).select_from(entities_tree).where(pred, *where)
            return conn.execute(q).scalar_one()

        v_narrow = best_of("children of a shot, visible_filter (EXISTS)", lambda: narrow(all_sets, shot))
        best_of(
            "all tasks of a project, visible_filter (EXISTS)",
            lambda: narrow(all_sets, entities_tree.c.path.like("/p1/%")),
        )
        v_one = best_of("count every visible row, one project", lambda: filtered(one_sets, False))
        best_of("count every visible row, all projects (informational)", lambda: filtered(all_sets, False))

    assert statistics.median(warm) < 0.002, "a check must stay under 2 ms (median: robust to a loaded machine)"
    assert v_all < 0.050, "visible() on 100,000 entities must stay under 50 ms"
    assert v_any < 0.050 * 4, "the self-contained UNION form of visible() regressed"
    assert v_narrow < 0.010, "a narrow query filtered with visible_filter must stay fast"
    assert v_one < 0.050, "listing one project's 10,000 visible entities must stay under 50 ms"
