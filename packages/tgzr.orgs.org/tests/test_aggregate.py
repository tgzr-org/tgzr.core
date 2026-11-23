from __future__ import annotations

import threading
import time
from datetime import datetime

import pytest
from org_spike.task import Task
from org_testing import command_context
from tgzr.orgs.eventstore import AggregateNotFound, ConcurrencyError, EventFilter


def test_create_change_reload(store, ctx):
    with command_context(ctx):
        t = Task(title="draft")
        p1 = store.save(t)
        t.rename("final")
        t.complete()
        p2 = store.save(t)

    assert p1 >= 1
    assert p2 > p1, "a command returns the position of its last event"
    loaded = store.load(Task, str(t.id))
    assert (loaded.title, loaded.done, loaded.version) == ("final", True, 3)


def test_every_event_records_required_metadata(store, ctx):
    with command_context(ctx):
        t = Task(title="a")
        t.rename("b")
        last = store.save(t)

    events = store.read(after=0)
    assert [e.position for e in events] == sorted(e.position for e in events)
    assert events[-1].position == last
    created, renamed = events
    assert created.event_type == "spike.Task.Created"
    assert renamed.event_type == "spike.Task.Renamed"
    for i, e in enumerate(events, start=1):
        assert e.aggregate_type == "spike.Task"
        assert e.aggregate_id == str(t.id)
        assert e.aggregate_version == i
        assert e.schema_version == 1
        assert isinstance(e.timestamp, datetime) and e.timestamp.tzinfo is not None
        assert e.actor == ctx.actor
        assert e.module == "spike"
    assert created.data == {"title": "a"}
    assert renamed.data == {"title": "b"}


def test_aggregates_need_no_context_to_be_built(store, ctx):
    """V3: who acted is recorded by the store from the AppendContext, not stamped
    on the event when it is triggered (event-store.md, "Aggregates")."""
    t = Task(title="nobody yet")
    assert t.version == 1 and len(t.pending_events) == 1
    store.save(t, context=ctx)
    assert store.read(after=0)[-1].actor == ctx.actor


def test_concurrent_modification_is_refused(store, ctx):
    with command_context(ctx):
        t = Task(title="a")
        store.save(t)
        one = store.load(Task, str(t.id))
        two = store.load(Task, str(t.id))
        one.rename("one")
        two.rename("two")
        store.save(one)
        with pytest.raises(ConcurrencyError):
            store.save(two)
    assert store.load(Task, str(t.id)).title == "one"


def test_load_unknown_aggregate(store):
    with pytest.raises(AggregateNotFound):
        store.load(Task, "00000000-0000-0000-0000-000000000000")


def test_read_with_filters_and_paging(store, ctx):
    with command_context(ctx):
        a, b = Task(title="a"), Task(title="b")
        a.complete()
        store.save(a, b)

    only_b = store.read(filter=EventFilter(stream_ids=frozenset({str(b.id)})))
    assert [e.aggregate_id for e in only_b] == [str(b.id)]
    completed = store.read(filter=EventFilter(event_types=frozenset({"spike.Task.Completed"})))
    assert [e.event_type for e in completed] == ["spike.Task.Completed"]

    first = store.read(after=0, limit=2)
    rest = store.read(after=first[-1].position, limit=10)
    assert len(first) == 2 and len(rest) == 1
    assert store.max_position() == rest[-1].position


def test_wait_for_new_wakes_up(store, ctx):
    assert store.wait_for_new(after=0, timeout=0.2) is False

    def later():
        time.sleep(0.2)
        with command_context(ctx):
            store.save(Task(title="late"))

    threading.Thread(target=later).start()
    t0 = time.monotonic()
    assert store.wait_for_new(after=0, timeout=5) is True
    assert time.monotonic() - t0 < 2
