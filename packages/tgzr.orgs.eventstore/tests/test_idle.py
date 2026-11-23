"""An idle org stays under 1% CPU (the regression test for handoff 16f's busy loop)."""

from __future__ import annotations

import time

from es_db import Db
from es_domain import AuditReaction, Collector, CountingProjection, TaskTitles, append_tasks
from tgzr.orgs.eventstore import EventFilter

IDLE_SECONDS = 3.0


def test_idle_scheduler_uses_under_one_percent_cpu(db: Db) -> None:
    store = db.store()
    append_tasks(store, "a", "b", "c")
    followers = [
        TaskTitles(),
        AuditReaction(),
        Collector(),
        CountingProjection("estest.filtered", EventFilter.of(event_types=["estest.Never.Happens"])),
    ]
    sched = db.scheduler(store, followers)
    sched.start()
    for f in followers:
        assert sched.wait_for(f.name, store.max_position(), timeout=10)
    time.sleep(0.5)  # let the reaction's own events settle; the store is caught up
    assert all(st["lag"] == 0 for st in sched.status().values()), sched.status()

    cpu0, wall0 = time.process_time(), time.perf_counter()
    time.sleep(IDLE_SECONDS)
    cpu, wall = time.process_time() - cpu0, time.perf_counter() - wall0
    sched.stop()
    share = cpu / wall
    print(f"idle CPU share: {share:.3%}")
    assert share < 0.01, f"idle follower scheduler used {share:.2%} CPU ({cpu * 1000:.0f} ms in {wall:.1f} s)"
