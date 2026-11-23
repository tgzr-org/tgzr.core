"""Module projections on the V3 log follower (V2 test_projection, adapted:
``ProjectionRunner`` became a ``ModuleProjectionFollower`` run by a
``FollowerScheduler``)."""

from __future__ import annotations

import random
import time

from org_spike.projection import TasksProjection, tasks_table
from org_spike.task import Task
from org_testing import command_context
from sqlalchemy import select
from tgzr.orgs.eventstore import FollowerScheduler
from tgzr.orgs.org.db import make_engine
from tgzr.orgs.org.projections import ModuleProjectionFollower


def dump(engine) -> list[tuple]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(select(tasks_table).order_by(tasks_table.c.id))]


def make_history(store, ctx, n_tasks=30, seed=7) -> list[Task]:
    rnd = random.Random(seed)
    tasks = []
    with command_context(ctx):
        for i in range(n_tasks):
            t = Task(title=f"t{i}")
            store.save(t)
            tasks.append(t)
        for _ in range(n_tasks * 2):
            t = rnd.choice(tasks)
            if rnd.random() < 0.8:
                t.rename(f"{t.title}'")
            elif not t.done:
                t.complete()
            store.save(t)
    return tasks


def runner_for(store, engine, projection, **kw) -> FollowerScheduler:
    with engine.begin() as conn:
        projection.metadata.create_all(conn)
    scheduler = FollowerScheduler(store, [ModuleProjectionFollower(projection, **kw)], backoff_base=0.001)
    scheduler.setup()
    return scheduler


def position(scheduler: FollowerScheduler, name: str = "spike.tasks") -> int:
    return scheduler.store.follower_position(name)


def test_rebuild_matches_incremental(store, engine, ctx):
    runner = runner_for(store, engine, TasksProjection(), batch_size=7)
    # Incremental: interleave writes and small batches.
    make_history(store, ctx, n_tasks=10, seed=1)
    runner.run_until_idle()
    make_history(store, ctx, n_tasks=10, seed=2)
    runner.run_until_idle()
    incremental = dump(engine)
    assert len(incremental) == 20
    assert position(runner) == store.max_position()

    runner.rebuild("spike.tasks")
    assert dump(engine) == incremental
    assert position(runner) == store.max_position()


class CountingProjection(TasksProjection):
    def __init__(self):
        super().__init__()
        self.seen: list[int] = []

    def handle(self, conn, event):
        self.seen.append(event.position)
        super().handle(conn, event)


def test_restart_resumes_from_stored_position(config, store, engine, ctx):
    make_history(store, ctx, n_tasks=5)
    first = CountingProjection()
    r1 = runner_for(store, engine, first)
    r1.run_until_idle()
    stopped_at = position(r1)
    assert first.seen[-1] == stopped_at

    with command_context(ctx):
        store.save(Task(title="after restart"))

    # "Restart": new engine, new scheduler, new projection instance.
    engine2 = make_engine(config)
    second = CountingProjection()
    from org_testing import TestStore

    store2 = TestStore(engine2)
    r2 = runner_for(store2, engine2, second)
    r2.run_until_idle()
    # Only the one new event is processed; nothing before the stored position.
    assert len(second.seen) == 1 and second.seen[0] > stopped_at
    store2.close()
    engine2.dispose()


def test_a_restarted_caught_up_follower_sleeps_while_the_log_is_idle(store, engine, ctx):
    make_history(store, ctx, n_tasks=3)
    first = runner_for(store, engine, TasksProjection())
    first.run_until_idle()

    # "Restart": a new scheduler over the caught-up projection, then an idle second.
    projection = CountingProjection()
    runner = runner_for(store, engine, projection)
    reads = 0
    original = store.read

    def counting(*a, **kw):
        nonlocal reads
        reads += 1
        return original(*a, **kw)

    store.read = counting  # type: ignore[method-assign]
    runner.start()
    try:
        time.sleep(1.5)
    finally:
        runner.stop()
        store.read = original  # type: ignore[method-assign]
    assert projection.seen == []
    assert reads <= 3  # at most a read per wake-up, not a busy loop


def test_failure_rolls_back_rows_and_position(store, engine, ctx):
    make_history(store, ctx, n_tasks=5)
    bad = TasksProjection(fail_on={4})
    runner = runner_for(store, engine, bad, batch_size=100)
    runner.run_until_idle(timeout=2)
    # The batch failed, then event 4 alone failed max_attempts times: halted
    # (projections halt by default), with events 1-3 applied event by event.
    status = runner.status()["spike.tasks"]
    assert status["status"] == "halted" and "injected" in status["last_error"]
    assert position(runner) == 3
    assert len(dump(engine)) == 3

    bad.fail_on.clear()
    runner.resume("spike.tasks")
    runner.run_until_idle()
    assert position(runner) == store.max_position()
    assert len(dump(engine)) == 5


def test_read_your_writes_with_background_follower(store, engine, ctx):
    runner = runner_for(store, engine, TasksProjection())
    runner.start()
    try:
        latencies = []
        for i in range(10):
            with command_context(ctx):
                t = Task(title=f"rw{i}")
                pos = store.save(t)
            t0 = time.monotonic()
            assert runner.wait_for("spike.tasks", pos, timeout=5), "projection did not reach min_position"
            latencies.append(time.monotonic() - t0)
            with engine.connect() as conn:
                row = conn.execute(select(tasks_table).where(tasks_table.c.id == str(t.id))).one()
            assert row.title == f"rw{i}"
        assert runner.status()["spike.tasks"]["last_error"] is None
        # Wake-up path (in-process signal / LISTEN-NOTIFY), not the 1 s poll:
        # the median must be far below one polling interval.
        latencies.sort()
        assert latencies[len(latencies) // 2] < 0.1, latencies
    finally:
        runner.stop()
