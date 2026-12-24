"""The log follower (event-store.md "The log follower"; M1 acceptance "Followers")."""

from __future__ import annotations

import threading
import time
from collections.abc import Sequence

import pytest
from es_db import Db
from es_domain import (
    AuditEntry,
    AuditReaction,
    Collector,
    CountingProjection,
    SimulatedCrash,
    Task,
    TaskTitles,
    append_tasks,
    ctx,
    task_stream,
    task_titles,
)
from sqlalchemy import Connection, select, update
from tgzr.orgs.eventstore import (
    AppendBatch,
    EventFilter,
    EventStore,
    EventStoreError,
    FollowerScheduler,
    Reaction,
    ReactionTx,
    StoredEvent,
    UnknownFollower,
)
from tgzr.orgs.eventstore.schema import followers


def _titles(store: EventStore) -> dict[str, str | None]:
    with store.engine.connect() as conn:
        return {str(r.task_id): r.title for r in conn.execute(select(task_titles)).all()}


def _audit_tasks(store: EventStore) -> list[str]:
    """task_id of every AuditEntry event in the log (duplicates included)."""
    flt = EventFilter.of(event_types=[AuditEntry.Recorded.TOPIC])
    return [str(e.data["task_id"]) for e in store.iter_events(filter=flt)]


# -- projections ----------------------------------------------------------------


def test_projection_follows_the_log(db: Db) -> None:
    store = db.store()
    proj = TaskTitles()
    sched = db.scheduler(store, [proj])
    ids = append_tasks(store, "a", "b")
    store.append(AppendBatch((task_stream(ids[0], 1, "a2"),), ctx()))
    assert sched.run_until_idle()
    assert _titles(store) == {ids[0]: "a2", ids[1]: "b"}
    assert store.follower_position(proj.name) == 3
    st = sched.status()[proj.name]
    assert st["kind"] == "projection" and st["status"] == "running" and st["lag"] == 0 and st["position"] == 3


def test_projection_and_checkpoint_commit_together_handler_failure(db: Db) -> None:
    """The handler writes, then fails before commit: no row is visible and the
    checkpoint does not move."""
    store = db.store()

    class WritesThenFails(TaskTitles):
        name = "estest.writes_then_fails"
        max_attempts = 1

        def handle(self, tx: Connection, events: Sequence[StoredEvent]) -> None:
            super().handle(tx, events)
            raise RuntimeError("crash after the writes, before the commit")

    proj = WritesThenFails()
    proj.poisoned = False
    sched = db.scheduler(store, [proj])
    append_tasks(store, "a")
    sched.run_until_idle()
    assert _titles(store) == {}
    assert store.follower_position(proj.name) == 0
    assert sched.status()[proj.name]["status"] == "halted"


def test_projection_and_checkpoint_commit_together_checkpoint_failure(db: Db) -> None:
    """Crash injection on the checkpoint itself: another runner moved it between
    the handler and the commit, so the compare-and-set fails and the handler's
    writes roll back."""
    store = db.store()

    class MovesCheckpoint(TaskTitles):
        name = "estest.moves_checkpoint"
        moved = False

        def handle(self, tx: Connection, events: Sequence[StoredEvent]) -> None:
            super().handle(tx, events)
            if not self.moved:
                self.moved = True
                # Same transaction: the scheduler's CAS from position 0 then fails.
                tx.execute(update(followers).where(followers.c.name == self.name).values(position=99))

    proj = MovesCheckpoint()
    proj.poisoned = False
    sched = db.scheduler(store, [proj])
    sched.setup()
    append_tasks(store, "a")
    st = sched._states[proj.name]  # pyright: ignore[reportPrivateUsage]
    assert sched._work(st)  # pyright: ignore[reportPrivateUsage]
    assert _titles(store) == {}
    assert store.follower_position(proj.name) == 0
    # The next run (no injected crash) commits rows and checkpoint together.
    assert sched.run_until_idle()
    assert len(_titles(store)) == 1 and store.follower_position(proj.name) == 1


def test_poison_event_halts_a_projection(db: Db) -> None:
    store = db.store()
    proj = TaskTitles()
    sched = db.scheduler(store, [proj])
    append_tasks(store, "a", "poison", "c")
    assert sched.run_until_idle()
    st = sched.status()[proj.name]
    assert st["status"] == "halted"
    assert st["attempts"] == 5
    assert "Poisoned" in str(st["last_error"])
    assert st["position"] == 1 and st["lag"] == 2
    assert store.follower_position(proj.name) == 1
    assert set(_titles(store).values()) == {"a"}  # the read model stops, never silently wrong
    with store.engine.connect() as conn:
        row = conn.execute(select(followers).where(followers.c.name == proj.name)).one()
    assert row.status == "halted" and row.attempts == 5 and "Poisoned" in row.last_error
    # A new process sees the halted follower too.
    fresh = db.scheduler(db.store(), [TaskTitles()])
    fresh.setup()
    assert fresh.status()[proj.name]["status"] == "halted"


def test_skip_parks_the_stuck_event_and_resumes(db: Db) -> None:
    store = db.store()
    proj = TaskTitles()
    sched = db.scheduler(store, [proj])
    append_tasks(store, "a", "poison", "c")
    sched.run_until_idle()
    assert sched.status()[proj.name]["status"] == "halted"
    dl_id = sched.skip(proj.name, by="admin|bob")
    assert sched.run_until_idle()
    assert set(_titles(store).values()) == {"a", "c"}
    assert sched.status()[proj.name]["status"] == "running"
    skipped = sched.dead_letters(state="skipped")
    assert [d.id for d in skipped] == [dl_id]
    assert skipped[0].position == 2 and skipped[0].resolved_by == "admin|bob"
    assert sched.dead_letters() == []  # nothing parked
    with pytest.raises(EventStoreError, match="not halted"):
        sched.skip(proj.name)


def test_resume_after_a_fix(db: Db) -> None:
    store = db.store()
    proj = TaskTitles()
    sched = db.scheduler(store, [proj])
    append_tasks(store, "a", "poison", "c")
    sched.run_until_idle()
    assert sched.status()[proj.name]["status"] == "halted"
    proj.poisoned = False  # the fix is deployed
    sched.resume(proj.name)
    assert sched.run_until_idle()
    assert set(_titles(store).values()) == {"a", "poison", "c"}
    st = sched.status()[proj.name]
    assert st["status"] == "running" and st["last_error"] is None and st["attempts"] == 0


def test_rebuild_replays_from_zero(db: Db) -> None:
    store = db.store()
    proj = TaskTitles()
    sched = db.scheduler(store, [proj])
    ids = append_tasks(store, "a", "b")
    sched.run_until_idle()
    with store.engine.begin() as conn:  # corrupt the read model
        conn.execute(update(task_titles).values(title="corrupt"))
    calls = proj.calls
    sched.rebuild(proj.name)
    assert proj.calls > calls
    assert _titles(store) == {ids[0]: "a", ids[1]: "b"}
    assert sched.status()[proj.name]["status"] == "running"
    assert store.follower_position(proj.name) == 2
    # Without waiting: the follower reports "rebuilding" until it caught up.
    sched.rebuild(proj.name, wait=False)
    assert sched.is_rebuilding(proj.name)
    assert sched.run_until_idle()
    assert not sched.is_rebuilding(proj.name)
    assert _titles(store) == {ids[0]: "a", ids[1]: "b"}


def test_rebuild_with_a_running_scheduler(db: Db) -> None:
    store = db.store()
    proj = TaskTitles()
    sched = db.scheduler(store, [proj])
    ids = append_tasks(store, "a", "b")
    sched.start()
    assert sched.wait_for(proj.name, 2, timeout=5)
    sched.rebuild(proj.name, timeout=10)
    assert _titles(store) == {ids[0]: "a", ids[1]: "b"}


def test_only_projections_can_be_rebuilt(db: Db) -> None:
    sched = db.scheduler(db.store(), [AuditReaction()])
    with pytest.raises(EventStoreError, match="only projections"):
        sched.rebuild("estest.audit")
    with pytest.raises(UnknownFollower):
        sched.rebuild("estest.nobody")
    with pytest.raises(EventStoreError, match="two followers"):
        sched.add(AuditReaction())


# -- reactions ----------------------------------------------------------------------


def test_reaction_dispatches_commands_with_causation(db: Db) -> None:
    store = db.store()
    reaction = AuditReaction()
    sched = db.scheduler(store, [reaction])
    ids = append_tasks(store, "a", "b")
    assert sched.run_until_idle()
    assert sorted(_audit_tasks(store)) == sorted(ids)
    audit = store.read(filter=EventFilter.of(event_types=[AuditEntry.Recorded.TOPIC]))
    created = {e.stream_id: e for e in store.read(filter=EventFilter.of(event_types=[Task.Created.TOPIC]))}
    for a in audit:
        cause = created[a.data["task_id"]]
        assert a.actor == "org|reaction:estest.audit" and a.module == "estest" and a.app == "org"
        assert a.causation_id == cause.event_id
        assert a.correlation_id == cause.correlation_id
    # The checkpoint covers the reaction's own events' positions too, once caught up.
    assert sched.run_until_idle()
    assert sched.status()[reaction.name]["lag"] == 0


def test_reaction_commands_applied_exactly_once_across_a_forced_restart(db: Db) -> None:
    store = db.store()
    reaction = AuditReaction()
    ids = append_tasks(store, *[f"t{i}" for i in range(6)])
    reaction.crash_at = 4  # the process "dies" while handling position 4
    sched = db.scheduler(store, [reaction])
    with pytest.raises(SimulatedCrash):
        sched.run_until_idle()
    assert sorted(_audit_tasks(store)) == sorted(ids[:3])

    # A new process: new engine, store and scheduler on the same database.
    store2 = db.store(db.engine())
    reaction2 = AuditReaction()
    sched2 = db.scheduler(store2, [reaction2])
    assert sched2.run_until_idle()
    assert reaction2.seen[0] == 4  # resumed at the event that was not committed
    assert sorted(_audit_tasks(store2)) == sorted(ids)  # each task exactly once


def test_reaction_crash_after_commit_does_not_repeat(db: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    """The commands and the checkpoint commit together: a crash right after the
    commit does not make a restarted process apply the commands again."""
    store = db.store()
    ids = append_tasks(store, "a", "b")
    real_append = store.append
    calls = {"n": 0}

    def append_then_die(batch: AppendBatch) -> object:
        result = real_append(batch)
        calls["n"] += 1
        if batch.tracking is not None and calls["n"] == 1:
            raise SimulatedCrash("died after the commit")
        return result

    monkeypatch.setattr(store, "append", append_then_die)
    sched = db.scheduler(store, [AuditReaction()])
    with pytest.raises(SimulatedCrash):
        sched.run_until_idle()
    assert len(_audit_tasks(store)) == 1

    store2 = db.store(db.engine())
    sched2 = db.scheduler(store2, [AuditReaction()])
    assert sched2.run_until_idle()
    assert sorted(_audit_tasks(store2)) == sorted(ids)


def test_two_schedulers_on_one_database_apply_once(db: Db) -> None:
    store1, store2 = db.store(), db.store(db.engine())
    ids = append_tasks(store1, *[f"t{i}" for i in range(20)])
    s1 = db.scheduler(store1, [AuditReaction()])
    s2 = db.scheduler(store2, [AuditReaction()])
    errors: list[BaseException] = []

    def run(s: FollowerScheduler) -> None:
        try:
            s.run_until_idle()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(s,)) for s in (s1, s2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    assert sorted(_audit_tasks(store1)) == sorted(ids)


def test_poison_event_is_parked_after_5_attempts_for_a_reaction(db: Db) -> None:
    store = db.store()
    reaction = AuditReaction()
    sched = db.scheduler(store, [reaction])
    ids = append_tasks(store, "a", "poison", "c")
    assert sched.run_until_idle()
    assert sorted(_audit_tasks(store)) == sorted([ids[0], ids[2]])  # the follower went on
    parked = sched.dead_letters()
    assert len(parked) == 1
    dl = parked[0]
    assert dl.follower == reaction.name and dl.position == 2 and dl.attempts == 5
    assert dl.state == "parked" and "Poisoned" in dl.error and "Traceback" in dl.traceback
    assert dl.first_failed_at.tzinfo is not None
    assert reaction.seen.count(2) == 6  # the failing batch, then 5 counted attempts alone
    assert sched.dead_letter_count() == 1
    st = sched.status()[reaction.name]
    assert st["status"] == "running" and st["lag"] == 0


def test_retry_a_dead_letter_twice_is_harmless(db: Db) -> None:
    store = db.store()
    reaction = AuditReaction()
    sched = db.scheduler(store, [reaction])
    ids = append_tasks(store, "a", "poison")
    sched.run_until_idle()
    (dl,) = sched.dead_letters()
    reaction.poisoned = False  # fixed
    sched.retry(dl.id, by="admin|bob")
    assert sorted(_audit_tasks(store)) == sorted(ids)
    assert sched.dead_letters() == []
    resolved = sched.dead_letters(state="resolved")
    assert [d.id for d in resolved] == [dl.id] and resolved[0].resolved_by == "admin|bob"
    sched.retry(dl.id)  # already resolved: nothing happens
    assert sorted(_audit_tasks(store)) == sorted(ids)
    # Even if the dead letter is parked again (a crash before resolve), the
    # idempotency key dl:<id> keeps the retry's commands from repeating.
    from tgzr.orgs.eventstore.schema import dead_letters

    with store.engine.begin() as conn:
        conn.execute(update(dead_letters).where(dead_letters.c.id == dl.id).values(state="parked"))
    sched.retry(dl.id)
    assert sorted(_audit_tasks(store)) == sorted(ids)
    with pytest.raises(EventStoreError, match="no dead letter"):
        sched.retry(12345)
    with pytest.raises(EventStoreError, match="no dead letter"):
        sched.resolve(12345)


def test_resolve_by_hand(db: Db) -> None:
    store = db.store()
    sched = db.scheduler(store, [AuditReaction()])
    append_tasks(store, "poison")
    sched.run_until_idle()
    (dl,) = sched.dead_letters()
    sched.resolve(dl.id, by="admin|carol")
    assert sched.dead_letters() == [] and sched.dead_letter_count() == 0
    assert sched.dead_letters(state=None, follower="estest.audit")[0].state == "resolved"


def test_reaction_with_always_conflicting_commands_is_parked(db: Db) -> None:
    """A handler whose commands conflict every time (here: it re-creates an
    existing deterministic id) is a poison event: parked, not retried forever."""
    from es_domain import Label

    class Conflicting(Reaction):
        name = "estest.conflicting"
        filter = EventFilter.of(event_types=[Task.Created.TOPIC])
        max_attempts = 2

        def handle(self, tx: ReactionTx, events: Sequence[StoredEvent]) -> None:
            tx.save(Label(name="taken"))

    store = db.store()
    store.append_aggregates(Label(name="taken"), context=ctx())
    append_tasks(store, "a")
    sched = db.scheduler(store, [Conflicting()])
    assert sched.run_until_idle(timeout=10)
    (dl,) = sched.dead_letters()
    assert "conflicted" in dl.error


# -- internal followers, read-your-writes, scheduling --------------------------------


def test_internal_follower_is_not_persistent(db: Db) -> None:
    store = db.store()
    append_tasks(store, "a", "b")
    col = Collector()
    sched = db.scheduler(store, [col])
    assert sched.run_until_idle()
    assert col.positions == [1, 2]
    with store.engine.connect() as conn:
        assert conn.execute(select(followers).where(followers.c.name == col.name)).first() is None
    # A new process replays from start_position (0 by default).
    col2 = Collector()
    sched2 = db.scheduler(db.store(), [col2])
    assert sched2.run_until_idle()
    assert col2.positions == [1, 2]


def test_wait_for_read_your_writes(db: Db) -> None:
    store = db.store()
    proj = TaskTitles()
    sched = db.scheduler(store, [proj])
    sched.start()
    try:
        ids = append_tasks(store, "a")
        pos = store.max_position()
        assert sched.wait_for(proj.name, pos, timeout=5)
        assert _titles(store) == {ids[0]: "a"}
        assert not sched.wait_for(proj.name, pos + 100, timeout=0.2)
    finally:
        sched.stop()
    assert not sched.running


def test_known_position_only_while_the_scheduler_runs_here(db: Db) -> None:
    store = db.store()
    proj = TaskTitles()
    sched = db.scheduler(store, [proj])
    append_tasks(store, "a")
    assert sched.known_position(proj.name) is None  # not started here: read the database
    sched.start()
    try:
        pos = store.max_position()
        assert sched.wait_for(proj.name, pos, timeout=5)
        assert sched.known_position(proj.name) == pos
        assert sched.known_position("estest.nobody") is None
    finally:
        sched.stop()
    assert sched.known_position(proj.name) is None


def test_wait_for_without_a_running_scheduler_does_the_work(db: Db) -> None:
    store = db.store()
    proj = TaskTitles()
    sched = db.scheduler(store, [proj])
    append_tasks(store, "a")
    assert sched.wait_for(proj.name, 1, timeout=2)
    assert len(_titles(store)) == 1


def test_running_scheduler_follows_new_events_quickly(db: Db) -> None:
    store = db.store()
    col = Collector()
    proj = TaskTitles()
    sched = db.scheduler(store, [col, proj, AuditReaction()])
    sched.start()
    advanced: list[tuple[str, int]] = []
    sched.on_advance.append(lambda name, pos: advanced.append((name, pos)))
    t0 = time.monotonic()
    append_tasks(store, "a", "b", "c")
    assert sched.wait_for(proj.name, 3, timeout=5)
    assert time.monotonic() - t0 < 2
    assert sched.wait_for(col.name, store.max_position(), timeout=5)
    assert advanced
    deadline = time.monotonic() + 5
    while len(_audit_tasks(store)) < 3 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert len(_audit_tasks(store)) == 3


def test_caught_up_filtered_follower_persists_its_position_lazily(db: Db) -> None:
    """A follower whose filter matches nothing records the head as known and
    writes the checkpoint only when far behind (no write per event)."""
    store = db.store()
    proj = CountingProjection("estest.nothing", EventFilter.of(event_types=["estest.Never.Happens"]))
    sched = db.scheduler(store, [proj])
    append_tasks(store, "a", "b")
    assert sched.run_until_idle()
    assert sched.status()[proj.name]["position"] == 2 and sched.status()[proj.name]["lag"] == 0
    assert store.follower_position(proj.name) == 0
    assert proj.handled == 0


def test_unknown_follower() -> None:
    sched = FollowerScheduler.__new__(FollowerScheduler)
    sched._states = {}  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(UnknownFollower, match="no follower named"):
        sched.get("estest.x")
