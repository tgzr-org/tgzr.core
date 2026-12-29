"""Aggregates without a library (event-store.md "Aggregates")."""

from __future__ import annotations

import pytest
from es_domain import Label, Task, ctx
from pydantic import ValidationError
from tgzr.orgs.eventstore import (
    AggregateNotFound,
    ConcurrencyError,
    EventStore,
    OrgAggregate,
    aggregate_class,
    aggregate_type_of_event,
    event,
    event_class,
    event_types,
)


def test_create_change_and_reload(store: EventStore) -> None:
    task = Task(title="draft")
    assert task.version == 1 and len(task.pending_events) == 1
    task.rename(title="final")
    assert task.title == "final" and task.version == 2
    result = store.append_aggregates(task, context=ctx())
    assert result.last_position == 2 and task.pending_events == []

    loaded = store.load(Task, task.id)
    assert loaded.id == task.id and loaded.title == "final" and loaded.version == 2
    assert loaded.pending_events == []
    loaded.rename(title="again")
    store.append_aggregates(loaded, context=ctx())
    assert store.load(Task, task.id).version == 3
    assert [e.stream_version for e in store.load_stream(Task.TOPIC, task.id)] == [1, 2, 3]
    assert repr(loaded).startswith("<Task ")


def test_several_aggregates_append_atomically(store: EventStore) -> None:
    a, b = Task(title="a"), Task(title="b")
    store.append_aggregates(a, b, context=ctx())
    stale = store.load(Task, a.id)
    fresh = store.load(Task, a.id)
    fresh.rename(title="moved")
    store.append_aggregates(fresh, context=ctx())
    stale.rename(title="lost")
    c = Task(title="c")
    with pytest.raises(ConcurrencyError):
        store.append_aggregates(c, stale, context=ctx())
    assert store.max_position() == 3  # c was not appended either


def test_expected_version_mismatch(store: EventStore) -> None:
    task = Task(title="x")
    store.append_aggregates(task, context=ctx())
    one, two = store.load(Task, task.id), store.load(Task, task.id)
    one.rename(title="one")
    two.rename(title="two")
    store.append_aggregates(one, context=ctx())
    with pytest.raises(ConcurrencyError):
        store.append_aggregates(two, context=ctx())
    assert store.load(Task, task.id).title == "one"


def test_unknown_aggregate(store: EventStore) -> None:
    with pytest.raises(AggregateNotFound, match="estest.Task"):
        store.load(Task, "nope")


def test_create_id_gives_deterministic_ids(store: EventStore) -> None:
    label = Label(name="urgent")
    assert label.id == "label-urgent" and label.color == "red"
    store.append_aggregates(label, context=ctx())
    # Creating it twice is a conflict on the same stream.
    with pytest.raises(ConcurrencyError):
        store.append_aggregates(Label(name="urgent", color="blue"), context=ctx())
    assert store.load(Label, "label-urgent").color == "red"


def test_explicit_id() -> None:
    assert Task(title="x", id="my-id").id == "my-id"  # pyright: ignore[reportCallIssue]


def test_event_arguments_are_validated() -> None:
    with pytest.raises(ValidationError):
        Task(title=123)  # pyright: ignore[reportArgumentType]
    task = Task(title="ok")
    with pytest.raises(ValidationError):
        task.rename(title=None)  # pyright: ignore[reportArgumentType]
    assert task.version == 1 and task.title == "ok"


def test_event_decorator_errors() -> None:
    with pytest.raises(TypeError, match="not fields of"):

        class Bad(OrgAggregate):  # pyright: ignore[reportUnusedClass]
            TOPIC = "estest.Bad"

            class Created(OrgAggregate.Created):
                TOPIC = "estest.Bad.Created"
                title: str

            @event(Created)
            def __init__(self, title: str, extra: int) -> None:
                pass

    # Module API 2: any event class may create an aggregate (contract events
    # are plain DomainEvents assigned on the aggregate).
    class Fine(OrgAggregate):  # pyright: ignore[reportUnusedClass]
        TOPIC = "estest.Fine"

        class Changed(OrgAggregate.Event):
            TOPIC = "estest.Fine.Changed"

        @event(Changed)
        def __init__(self) -> None:
            pass

    assert Fine().version == 1

    with pytest.raises(TypeError, match="needs an event class"):
        event(int)  # pyright: ignore[reportArgumentType]

    with pytest.raises(TypeError, match="explicit TOPIC"):

        class NoTopic(OrgAggregate):  # pyright: ignore[reportUnusedClass]
            pass

    with pytest.raises(TypeError, match="must start with"):

        class WrongPrefix(OrgAggregate):  # pyright: ignore[reportUnusedClass]
            TOPIC = "estest.WrongPrefix"

            class Created(OrgAggregate.Created):
                TOPIC = "elsewhere.Created"


def test_method_on_uncreated_aggregate() -> None:
    blank = Task.__new__(Task)
    blank._tgzr_id = None  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(RuntimeError, match="never created"):
        blank.rename(title="x")


def test_registry() -> None:
    assert aggregate_class(Task.TOPIC) is Task
    assert event_class(Task.Created.TOPIC) is Task.Created
    assert event_class("not.loaded.Event") is None
    assert aggregate_type_of_event(Task.Renamed.TOPIC) == Task.TOPIC
    assert aggregate_type_of_event("gone.Thing.Happened") == "gone.Thing"
    assert event_types(Task) == [Task.Created.TOPIC, Task.Renamed.TOPIC]


def test_append_only_while_the_log_is_unchanged(store):
    from tgzr.orgs.eventstore import EventFilter, LogChanged, Unchanged

    labels = EventFilter.of(stream_types=[Label.TOPIC])
    seen = store.max_position()
    store.append_aggregates(Task(title="another kind of event"), context=ctx())
    store.append_aggregates(Label(name="a", color="red"), context=ctx(), unchanged=[Unchanged(labels, seen)])
    late = Label(name="b", color="red")
    with pytest.raises(LogChanged):
        store.append_aggregates(late, context=ctx(), unchanged=[Unchanged(labels, seen)])
    # Nothing was written, and the aggregate can still be saved.
    store.append_aggregates(late, context=ctx(), unchanged=[Unchanged(labels, store.max_position())])
