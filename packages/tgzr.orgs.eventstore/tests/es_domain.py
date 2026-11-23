"""Test domain for the event store tests: aggregates, events and followers.

Every topic starts with ``estest.`` (the aggregate registry is process-global).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import Column, Connection, Integer, MetaData, String, Table, delete, insert, update
from tgzr.orgs.eventstore import (
    ORG_SELF,
    AppendContext,
    EventFilter,
    EventStore,
    InternalFollower,
    NewEvent,
    OrgAggregate,
    Projection,
    Reaction,
    ReactionTx,
    StoredEvent,
    StreamAppend,
    event,
)


class Task(OrgAggregate):
    TOPIC = "estest.Task"

    class Created(OrgAggregate.Created):
        TOPIC = "estest.Task.Created"
        title: str

    class Renamed(OrgAggregate.Event):
        TOPIC = "estest.Task.Renamed"
        title: str

    title: str

    @event(Created)
    def __init__(self, title: str) -> None:
        self.title = title

    @event(Renamed)
    def rename(self, title: str) -> None:
        self.title = title


class Label(OrgAggregate):
    """Deterministic ids through ``create_id``."""

    TOPIC = "estest.Label"

    class Created(OrgAggregate.Created):
        TOPIC = "estest.Label.Created"
        name: str
        color: str = "red"

    name: str

    @staticmethod
    def create_id(name: str) -> str:
        return f"label-{name}"

    @event(Created)
    def __init__(self, name: str, color: str = "red") -> None:
        self.name = name
        self.color = color


class Person(OrgAggregate):
    """Personal data: ``name`` and ``email`` are encrypted with the person's key."""

    TOPIC = "estest.Person"

    class Registered(OrgAggregate.Created):
        TOPIC = "estest.Person.Registered"
        PERSONAL_FIELDS = ("name", "email")
        name: str
        email: str | None = None

    class Renamed(OrgAggregate.Event):
        TOPIC = "estest.Person.Renamed"
        PERSONAL_FIELDS = ("name",)
        name: str

    name: str | None
    email: str | None

    @event(Registered)
    def __init__(self, name: str, email: str | None = None) -> None:
        self.name = name
        self.email = email

    @event(Renamed)
    def rename(self, name: str) -> None:
        self.name = name


class Note(OrgAggregate):
    """Upcasting: v1 of ``Written`` had ``text``; v2 has ``body`` and ``tags``."""

    TOPIC = "estest.Note"

    class Written(OrgAggregate.Created):
        TOPIC = "estest.Note.Written"
        class_version = 2
        body: str
        tags: list[str]

        @staticmethod
        def upcast_v1_v2(data: dict[str, Any]) -> dict[str, Any]:
            data["body"] = data.pop("text")
            data.setdefault("tags", [])
            return data

    body: str

    @event(Written)
    def __init__(self, body: str, tags: list[str]) -> None:
        self.body = body
        self.tags = tags


# What the Member upcaster saw in the personal field (it must be a marker).
UPCASTER_SAW: list[Any] = []


class Member(OrgAggregate):
    """An upcaster moving a personal field: v1 ``mail`` became v2 ``email``."""

    TOPIC = "estest.Member"

    class Joined(OrgAggregate.Created):
        TOPIC = "estest.Member.Joined"
        class_version = 2
        PERSONAL_FIELDS = ("email",)
        email: str | None

        @staticmethod
        def upcast_v1_v2(data: dict[str, Any]) -> dict[str, Any]:
            UPCASTER_SAW.append(data.get("mail"))
            data["email"] = data.pop("mail")
            return data

    email: str | None

    @event(Joined)
    def __init__(self, email: str | None) -> None:
        self.email = email


class AuditEntry(OrgAggregate):
    """Written by :class:`AuditReaction`, one per task (random ids, so a
    duplicate command would show up as a second entry)."""

    TOPIC = "estest.AuditEntry"

    class Recorded(OrgAggregate.Created):
        TOPIC = "estest.AuditEntry.Recorded"
        task_id: str
        title: str

    @event(Recorded)
    def __init__(self, task_id: str, title: str) -> None:
        self.task_id = task_id
        self.title = title


# ---------------------------------------------------------------------------
# projection tables
# ---------------------------------------------------------------------------

es_metadata = MetaData()

task_titles = Table(
    "es_task_titles",
    es_metadata,
    Column("task_id", String(200), primary_key=True),
    Column("title", String(400), nullable=True),
)

person_names = Table(
    "es_person_names",
    es_metadata,
    Column("person_id", String(200), primary_key=True),
    Column("name", String(400), nullable=True),
)

counters = Table(
    "es_counters",
    es_metadata,
    Column("name", String(200), primary_key=True),
    Column("value", Integer, nullable=False),
)


class Poisoned(Exception):
    pass


class TaskTitles(Projection):
    """Task id -> title. Fails on a task titled ``poison`` while ``poisoned``."""

    name = "estest.task_titles"
    filter = EventFilter.of(stream_types=[Task.TOPIC])

    def __init__(self) -> None:
        self.poisoned = True
        self.calls = 0

    def handle(self, tx: Connection, events: Sequence[StoredEvent]) -> None:
        self.calls += 1
        for ev in events:
            title = ev.data["title"]
            if title == "poison" and self.poisoned:
                raise Poisoned(f"cannot project {ev.position}")
            if ev.event_type == Task.Created.TOPIC:
                tx.execute(insert(task_titles).values(task_id=ev.stream_id, title=title))
            else:
                tx.execute(update(task_titles).where(task_titles.c.task_id == ev.stream_id).values(title=title))

    def reset(self, conn: Connection) -> None:
        conn.execute(delete(task_titles))


class PersonNames(Projection):
    name = "estest.person_names"
    filter = EventFilter.of(stream_types=[Person.TOPIC])
    holds_personal_data = True

    def handle(self, tx: Connection, events: Sequence[StoredEvent]) -> None:
        for ev in events:
            if ev.event_type == Person.Registered.TOPIC:
                tx.execute(insert(person_names).values(person_id=ev.stream_id, name=ev.data["name"]))
            else:
                tx.execute(
                    update(person_names).where(person_names.c.person_id == ev.stream_id).values(name=ev.data["name"])
                )

    def reset(self, conn: Connection) -> None:
        conn.execute(delete(person_names))


class AuditReaction(Reaction):
    """For every created task, record an :class:`AuditEntry`."""

    name = "estest.audit"
    filter = EventFilter.of(event_types=[Task.Created.TOPIC])

    def __init__(self) -> None:
        self.poisoned = True
        self.seen: list[int] = []
        self.crash_at: int | None = None  # position at which handle raises a BaseException

    def handle(self, tx: ReactionTx, events: Sequence[StoredEvent]) -> None:
        for ev in events:
            self.seen.append(ev.position)
            if self.crash_at == ev.position:
                raise SimulatedCrash(ev.position)
            if ev.data["title"] == "poison" and self.poisoned:
                raise Poisoned(f"cannot react to {ev.position}")
            tx.save(AuditEntry(task_id=ev.stream_id, title=ev.data["title"]))


class SimulatedCrash(BaseException):  # noqa: N818 - not an error: the process "dies"
    """Not an Exception: escapes the scheduler like a killed process."""


class Collector(InternalFollower):
    """An in-memory reader (no checkpoint row)."""

    name = "estest.collector"
    persistent = False

    def __init__(self, name: str = "estest.collector") -> None:
        self.name = name
        self.positions: list[int] = []

    def handle(self, tx: Connection, events: Sequence[StoredEvent]) -> None:
        self.positions.extend(e.position for e in events)


class CountingProjection(Projection):
    """Counts handled events in a table row (for idle and checkpoint tests)."""

    def __init__(self, name: str, flt: EventFilter | None = None) -> None:
        self.name = name
        self.filter = flt or EventFilter()
        self.handled = 0

    def handle(self, tx: Connection, events: Sequence[StoredEvent]) -> None:
        self.handled += len(events)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def ctx(**kwargs: Any) -> AppendContext:
    """A fresh context (new command id) for one append."""
    kwargs.setdefault("actor", "https://idp.test|alice")
    kwargs.setdefault("module", "estest")
    return AppendContext(**kwargs)


def task_stream(stream_id: str, expected_version: int, *titles: str, access_object: str = ORG_SELF) -> StreamAppend:
    """Append ``titles`` to a task stream: Created first for a new stream, then Renamed."""
    evs: list[NewEvent] = []
    for i, title in enumerate(titles):
        cls = Task.Created if expected_version + i == 0 else Task.Renamed
        evs.append(NewEvent(cls, {"title": title}))
    return StreamAppend(Task.TOPIC, stream_id, expected_version, tuple(evs), access_object)


def append_tasks(store: EventStore, *titles: str, **ctx_kwargs: Any) -> list[str]:
    """Create one task per title, each in its own append. Returns the task ids."""
    ids: list[str] = []
    for title in titles:
        task = Task(title=title)
        store.append_aggregates(task, context=ctx(**ctx_kwargs))
        ids.append(task.id)
    return ids
