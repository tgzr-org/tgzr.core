"""Old events are read through upcasters after a schema change (spec: Upgrades).

``Note.Created`` is at schema version 2 (adds ``priority``). We write a raw
version-1 record, as an older module release would have, then read it back
through the current code: the aggregate, the log reader and a projection all
see the upcast shape.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from org_testing import command_context
from sqlalchemy import insert
from tgzr.orgs.eventstore import OrgAggregate, event
from tgzr.orgs.eventstore.schema import events


class Note(OrgAggregate):
    TOPIC = "uptest.Note"

    class Created(OrgAggregate.Created):
        TOPIC = "uptest.Note.Created"
        class_version = 2
        title: str
        priority: str

        @staticmethod
        def upcast_v1_v2(state: dict) -> dict:
            return {**state, "priority": "normal"}

    @event(Created)
    def __init__(self, title: str, priority: str) -> None:
        self.title = title
        self.priority = priority


def write_v1_note(store) -> str:
    """Simulate an event persisted by the previous module release (v1)."""
    note_id = str(uuid4())
    # Test writes the row directly on purpose: production code never writes raw.
    with store.engine.begin() as conn:
        conn.execute(
            insert(events).values(
                event_id=str(uuid4()),
                stream_type="uptest.Note",
                stream_id=note_id,
                stream_version=1,
                event_type="uptest.Note.Created",
                schema_version=1,  # no "priority" yet
                occurred_at=datetime.now(UTC),
                actor="old-user",
                app="",
                module="uptest",
                access_object="org:self",
                data={"title": "legacy"},
                metadata={},
            )
        )
    return note_id


def test_v1_event_is_upcast_on_load_and_read(store, ctx):
    old_id = write_v1_note(store)

    note = store.load(Note, old_id)
    assert (note.title, note.priority) == ("legacy", "normal")

    (ev,) = store.read(after=0)
    assert ev.event_type == "uptest.Note.Created"
    assert ev.schema_version == 2
    assert ev.data == {"title": "legacy", "priority": "normal"}
    assert ev.actor == "old-user"


def test_v2_events_round_trip_alongside_v1(store, ctx):
    old_id = write_v1_note(store)
    with command_context(ctx):
        new = Note(title="fresh", priority="high")
        store.save(new)
    by_id = {e.aggregate_id: e for e in store.read(after=0)}
    assert by_id[old_id].data["priority"] == "normal"
    assert by_id[str(new.id)].data["priority"] == "high"
    assert store.load(Note, str(new.id)).priority == "high"
