"""Reading (event-store.md "Reading"; M1 acceptance "Read") and upcasting."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from es_db import Db
from es_domain import Label, Note, Task, append_tasks, ctx, task_stream
from sqlalchemy import insert
from tgzr.orgs.eventstore import AppendBatch, EventFilter, EventStore, NewEvent, StreamAppend
from tgzr.orgs.eventstore.schema import events


def _noise(store: EventStore, n: int) -> None:
    """``n`` label events that match none of the task filters below."""
    for i in range(n):
        store.append_aggregates(Label(name=f"n{uuid.uuid4().hex}-{i}"), context=ctx())


def test_read_after_and_limit(store: EventStore) -> None:
    append_tasks(store, *[f"t{i}" for i in range(10)])
    assert [e.position for e in store.read(after=3, limit=4)] == [4, 5, 6, 7]
    assert store.read(after=10) == []
    assert len(list(store.iter_events(page=3))) == 10


@pytest.mark.parametrize("column", ["event_types", "stream_types", "stream_ids", "access_objects", "correlation_id"])
def test_each_filter_applies_before_limit(store: EventStore, column: str) -> None:
    """Matching events sit behind many non-matching ones: a Python-side filter
    after LIMIT would return nothing (V2's early-stop bug)."""
    corr = str(uuid.uuid4())
    _noise(store, 30)
    matching = StreamAppend(
        Task.TOPIC,
        "wanted",
        0,
        tuple(NewEvent(Task.Created if i == 0 else Task.Renamed, {"title": f"v{i}"}) for i in range(4)),
        access_object="entity:wanted",
    )
    store.append(AppendBatch((matching,), ctx(correlation_id=corr)))
    _noise(store, 5)
    flt = {
        "event_types": EventFilter.of(event_types=[Task.Renamed.TOPIC]),
        "stream_types": EventFilter.of(stream_types=[Task.TOPIC]),
        "stream_ids": EventFilter.of(stream_ids=["wanted"]),
        "access_objects": EventFilter.of(access_objects=["entity:wanted"]),
        "correlation_id": EventFilter.of(correlation_id=corr),
    }[column]
    got = store.read(after=0, limit=3, filter=flt)
    assert len(got) == 3
    assert all(e.stream_id == "wanted" for e in got)
    expected_first = 32 if column == "event_types" else 31  # the Created event is position 31
    assert got[0].position == expected_first
    assert [e.position for e in got] == sorted(e.position for e in got)


def test_filters_combine_with_and(store: EventStore) -> None:
    store.append(AppendBatch((task_stream("a", 0, "x", "y"), task_stream("b", 0, "z")), ctx()))
    flt = EventFilter.of(stream_types=[Task.TOPIC], stream_ids=["a", "b"], event_types=[Task.Renamed.TOPIC])
    assert [(e.stream_id, e.data["title"]) for e in store.read(filter=flt)] == [("a", "y")]
    assert EventFilter().is_empty and not flt.is_empty
    assert store.read(filter=EventFilter()) == store.read()


def test_paging_with_a_stream_filter_reads_every_matching_event(store: EventStore) -> None:
    versions = dict.fromkeys(["s0", "s1", "s2", "s3", "s4"], 0)
    for round_ in range(10):
        for sid in versions:
            store.append(AppendBatch((task_stream(sid, versions[sid], *[f"{round_}"] * 3),), ctx()))
            versions[sid] += 3
    flt = EventFilter.of(stream_ids=["s3"])
    seen: list[int] = []
    after = 0
    while True:
        page = store.read(after=after, limit=7, filter=flt)
        if not page:
            break
        seen.extend(e.stream_version for e in page)
        after = page[-1].position
    assert seen == list(range(1, 31))
    assert [e.stream_version for e in store.load_stream(Task.TOPIC, "s3")] == list(range(1, 31))


def test_read_inside_a_connection(store: EventStore) -> None:
    append_tasks(store, "a", "b")
    with store.engine.connect() as conn:
        assert [e.position for e in store.read(conn=conn)] == [1, 2]


def _raw_insert(store: EventStore, **values: object) -> None:
    row: dict[str, object] = {
        "event_id": str(uuid.uuid4()),
        "stream_version": 1,
        "schema_version": 1,
        "occurred_at": datetime.now(UTC),
        "actor": "https://idp.test|v1",
        "app": "",
        "module": "estest",
        "command_id": str(uuid.uuid4()),
        "correlation_id": None,
        "causation_id": None,
        "access_object": "org:self",
        "traceparent": None,
        "metadata": {},
    }
    row.update(values)
    with store.engine.begin() as conn:
        conn.execute(insert(events).values(**row))


def test_upcast_on_read_and_on_load(store: EventStore) -> None:
    _raw_insert(
        store,
        stream_type=Note.TOPIC,
        stream_id="n1",
        event_type=Note.Written.TOPIC,
        data={"text": "written by v1"},
    )
    ev = store.read()[0]
    assert ev.schema_version == 2
    assert ev.data == {"body": "written by v1", "tags": []}
    note = store.load(Note, "n1")
    assert note.body == "written by v1" and note.version == 1
    # A current event is stored at version 2 and read unchanged.
    store.append_aggregates(Note(body="v2", tags=["x"]), context=ctx())
    assert store.read()[-1].schema_version == 2


def test_unknown_event_types_are_read_as_stored(store: EventStore) -> None:
    """Events of modules that are not loaded stay readable (not upcast)."""
    _raw_insert(
        store,
        stream_type="gone.Thing",
        stream_id="x",
        event_type="gone.Thing.Happened",
        schema_version=3,
        data={"a": 1},
    )
    ev = store.read()[0]
    assert ev.event_type == "gone.Thing.Happened" and ev.schema_version == 3 and ev.data == {"a": 1}


def test_stored_event_aliases_and_timezone(db: Db) -> None:
    store = db.store()
    store.append(AppendBatch((task_stream("t", 0, "a", "b"),), ctx()))
    ev = store.read()[1]
    assert ev.aggregate_type == Task.TOPIC == ev.stream_type
    assert ev.aggregate_id == "t" == ev.stream_id
    assert ev.aggregate_version == 2 == ev.stream_version
    assert ev.timestamp == ev.occurred_at and ev.timestamp.tzinfo is not None
