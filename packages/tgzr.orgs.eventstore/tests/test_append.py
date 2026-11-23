"""Appending (event-store.md "Appending", M1 acceptance "Append")."""

from __future__ import annotations

import random
import threading
import time
import uuid
from datetime import timedelta

import pytest
from es_db import Db
from es_domain import Task, append_tasks, ctx, task_stream
from tgzr.orgs.eventstore import (
    AppendBatch,
    ConcurrencyError,
    EventStore,
    Idempotency,
    IdempotencyKeyReused,
    Tracking,
)
from tgzr.orgs.eventstore.types import uuid7


def test_append_assigns_positions_versions_and_context(store: EventStore) -> None:
    c = ctx(app="desktop", correlation_id=str(uuid.uuid4()), causation_id=str(uuid.uuid4()))
    result = store.append(AppendBatch((task_stream("t1", 0, "a", "b"), task_stream("t2", 0, "c")), c))
    assert (result.first_position, result.last_position) == (1, 3)
    assert result.position == 3
    assert result.command_id == c.command_id
    assert len(result.event_ids) == 3 and not result.replayed
    evs = store.read()
    assert [(e.stream_id, e.stream_version) for e in evs] == [("t1", 1), ("t1", 2), ("t2", 1)]
    assert [e.event_id for e in evs] == list(result.event_ids)
    e = evs[0]
    assert e.event_type == Task.Created.TOPIC and evs[1].event_type == Task.Renamed.TOPIC
    assert (e.actor, e.app, e.module) == (c.actor, "desktop", "estest")
    assert (e.command_id, e.correlation_id, e.causation_id) == (c.command_id, c.correlation_id, c.causation_id)
    assert e.access_object == "org:self" and e.schema_version == 1
    assert store.max_position() == 3
    assert store.stream_version(Task.TOPIC, "t1") == 2
    assert store.stream_version(Task.TOPIC, "missing") == 0


def test_correlation_defaults_to_command_id(store: EventStore) -> None:
    c = ctx()
    store.append(AppendBatch((task_stream("t", 0, "a"),), c))
    assert store.read()[0].correlation_id == c.command_id


def test_empty_append_writes_nothing(store: EventStore) -> None:
    result = store.append(AppendBatch((), ctx()))
    assert result.first_position is None and result.last_position is None and result.position == 0
    assert store.max_position() == 0


def test_timestamps_are_timezone_aware(store: EventStore) -> None:
    append_tasks(store, "a")
    ev = store.read()[0]
    assert ev.occurred_at.tzinfo is not None
    assert ev.occurred_at.utcoffset() == timedelta(0)


def test_wrong_expected_version_is_a_concurrency_error(store: EventStore) -> None:
    store.append(AppendBatch((task_stream("t", 0, "a"),), ctx()))
    with pytest.raises(ConcurrencyError, match="reload"):
        store.append(AppendBatch((task_stream("t", 0, "again"),), ctx()))
    with pytest.raises(ConcurrencyError):
        store.append(AppendBatch((task_stream("t", 5, "ahead"),), ctx()))
    # A failing stream rolls back the whole batch.
    with pytest.raises(ConcurrencyError):
        store.append(AppendBatch((task_stream("other", 0, "x"), task_stream("t", 0, "y")), ctx()))
    assert store.max_position() == 1


def test_concurrent_appends_to_one_stream_exactly_one_wins(db: Db) -> None:
    store = db.store()
    store.append(AppendBatch((task_stream("hot", 0, "v1"),), ctx()))
    n = 8
    barrier = threading.Barrier(n)
    wins: list[int] = []
    conflicts: list[int] = []
    others: list[BaseException] = []

    def writer(i: int) -> None:
        barrier.wait()
        try:
            store.append(AppendBatch((task_stream("hot", 1, f"w{i}"),), ctx()))
            wins.append(i)
        except ConcurrencyError:
            conflicts.append(i)
        except BaseException as exc:  # noqa: BLE001
            others.append(exc)

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not others, others
    assert len(wins) == 1 and len(conflicts) == n - 1
    assert store.stream_version(Task.TOPIC, "hot") == 2
    assert store.read()[-1].data["title"] == f"w{wins[0]}"


SLOW_TRIGGER = """
CREATE OR REPLACE FUNCTION "{schema}".es_slow_commit() RETURNS trigger AS $$
BEGIN PERFORM pg_sleep(random() * 0.004); RETURN NEW; END $$ LANGUAGE plpgsql;
CREATE TRIGGER es_slow_commit AFTER INSERT ON "{schema}".events
FOR EACH ROW EXECUTE FUNCTION "{schema}".es_slow_commit();
"""


@pytest.mark.postgres
def test_pg_concurrent_writers_commit_in_position_order(pg_db: Db) -> None:
    """8 writers on different streams; a tight reader of read(after=...) misses nothing.

    An AFTER INSERT trigger sleeps between position assignment and commit, which
    makes a skipped event likely if commits could happen out of position order.
    """
    engine = pg_db.engine(pool_size=20)
    with engine.begin() as conn:
        conn.exec_driver_sql(SLOW_TRIGGER.format(schema=pg_db.pg_schema))
    store = pg_db.store(engine)
    writers, per_writer = 8, 25
    seen: list[int] = []
    done = threading.Event()
    errors: list[BaseException] = []

    def writer(w: int) -> None:
        try:
            for i in range(per_writer):
                store.append(AppendBatch((task_stream(f"w{w}-{i}", 0, "x"),), ctx()))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    def reader() -> None:
        last = 0
        while True:
            batch = store.read(after=last, limit=50)
            if batch:
                seen.extend(e.position for e in batch)
                last = batch[-1].position
            elif done.is_set():
                tail = store.read(after=last, limit=10_000)
                seen.extend(e.position for e in tail)
                return

    r = threading.Thread(target=reader)
    r.start()
    ws = [threading.Thread(target=writer, args=(w,)) for w in range(writers)]
    for t in ws:
        t.start()
    for t in ws:
        t.join()
    done.set()
    r.join(timeout=60)
    assert not errors, errors
    every = [e.position for e in store.read(limit=10_000)]
    assert len(every) == writers * per_writer
    assert seen == sorted(seen), "the reader saw positions out of order"
    assert len(seen) == len(set(seen)), "the reader saw an event twice"
    assert set(every) - set(seen) == set(), "the reader skipped events that committed late"


# -- idempotency ----------------------------------------------------------------


def test_idempotent_replay_returns_the_same_result_and_appends_nothing(store: EventStore) -> None:
    idem = Idempotency("https://idp.test|alice", "key-1", "hash-a", {"task_id": "t"})
    first = store.append(AppendBatch((task_stream("t", 0, "a", "b"),), ctx(), idempotency=idem))
    assert not first.replayed and first.response == {"task_id": "t"}
    again = store.append(AppendBatch((task_stream("t", 0, "a", "b"),), ctx(), idempotency=idem))
    assert again.replayed
    assert again.command_id == first.command_id
    assert (again.first_position, again.last_position) == (first.first_position, first.last_position)
    assert again.event_ids == first.event_ids
    assert again.response == {"task_id": "t"}
    assert store.max_position() == 2
    # The same key for another principal is another request.
    other = Idempotency("https://idp.test|bob", "key-1", "hash-a")
    assert not store.append(AppendBatch((task_stream("t2", 0, "c"),), ctx(), idempotency=other)).replayed


def test_reused_idempotency_key_with_another_request_is_refused(store: EventStore) -> None:
    store.append(AppendBatch((task_stream("t", 0, "a"),), ctx(), idempotency=Idempotency("p", "k", "h1")))
    with pytest.raises(IdempotencyKeyReused, match="new Idempotency-Key") as info:
        store.append(AppendBatch((task_stream("u", 0, "b"),), ctx(), idempotency=Idempotency("p", "k", "h2")))
    assert (info.value.principal, info.value.key) == ("p", "k")
    assert store.max_position() == 1


def test_idempotent_empty_append_is_recorded(store: EventStore) -> None:
    idem = Idempotency("p", "noop", "h")
    assert not store.append(AppendBatch((), ctx(), idempotency=idem)).replayed
    replay = store.append(AppendBatch((), ctx(), idempotency=idem))
    assert replay.replayed and replay.last_position is None


def test_prune_idempotency(store: EventStore) -> None:
    store.append(AppendBatch((task_stream("t", 0, "a"),), ctx(), idempotency=Idempotency("p", "k", "h")))
    assert store.prune_idempotency(timedelta(days=7)) == 0
    time.sleep(0.01)
    assert store.prune_idempotency(timedelta(0)) == 1
    # Pruned: the key is free again.
    again = store.append(AppendBatch((task_stream("u", 0, "b"),), ctx(), idempotency=Idempotency("p", "k", "h2")))
    assert not again.replayed


# -- tracking ---------------------------------------------------------------------


def test_tracking_compare_and_set(store: EventStore) -> None:
    store.ensure_follower("estest.r", "reaction")
    store.ensure_follower("estest.r", "reaction")  # idempotent
    store.append(AppendBatch((task_stream("t", 0, "a"),), ctx(), tracking=Tracking("estest.r", 0, 5)))
    assert store.follower_position("estest.r") == 5
    assert store.tracking_position("estest.r") == 5
    with pytest.raises(ConcurrencyError, match="not at position 0"):
        store.append(AppendBatch((task_stream("u", 0, "b"),), ctx(), tracking=Tracking("estest.r", 0, 7)))
    assert store.follower_position("estest.r") == 5
    assert store.max_position() == 1  # the failed batch appended nothing
    with pytest.raises(ConcurrencyError, match="not registered"):
        store.append(AppendBatch((), ctx(), tracking=Tracking("estest.unknown", 0, 1)))
    # A tracking-only append (a reaction that dispatched nothing) moves the checkpoint.
    store.append(AppendBatch((), ctx(), tracking=Tracking("estest.r", 5, 6)))
    assert store.follower_position("estest.r") == 6


# -- ids --------------------------------------------------------------------------


def test_uuid7_is_time_ordered() -> None:
    a = uuid7()
    time.sleep(0.002)
    b = uuid7()
    assert a.version == 7 and b.version == 7
    assert a.variant == uuid.RFC_4122
    assert str(a) < str(b) and a.int < b.int
    ids = []
    for _ in range(5):
        ids.append(uuid7())
        time.sleep(0.002)
    assert ids == sorted(ids, key=lambda u: u.int)
    assert len({uuid7() for _ in range(1000)}) == 1000


def test_event_ids_are_uuid7(store: EventStore) -> None:
    append_tasks(store, "a")
    assert uuid.UUID(store.read()[0].event_id).version == 7


def test_appends_from_two_engines_interleave(db: Db) -> None:
    """Two engines (two processes) appending in turn get gapless positions."""
    s1, s2 = db.store(), db.store(db.engine())
    for i in range(20):
        s = random.choice([s1, s2])
        s.append(AppendBatch((task_stream(f"t{i}", 0, "x"),), ctx()))
    assert [e.position for e in s1.read(limit=100)] == list(range(1, 21))
