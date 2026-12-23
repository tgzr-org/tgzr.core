"""Fixture module 'notes', release 2.0.0: Created gains 'priority' (schema v2,
upcast from v1) and the projection is marked for rebuild on upgrade."""

from pathlib import Path

from pydantic import BaseModel
from sqlalchemy import Column, MetaData, String, Table, insert
from tgzr.orgs.org.modules import Module, OrgAggregate, Projection, event

module = Module(
    "notes",
    "2.0.0",
    publisher="platform",
    migrations=Path(__file__).parent / "migrations",
    rebuild_on_upgrade=("notes.notes",),
)


class Note(OrgAggregate):
    TOPIC = "notes.Note"

    class Created(OrgAggregate.Created):
        TOPIC = "notes.Note.Created"
        class_version = 2
        text: str
        priority: str

        @staticmethod
        def upcast_v1_v2(state: dict) -> dict:
            return {**state, "priority": "normal"}

    @event(Created)
    def __init__(self, text: str, priority: str) -> None:
        self.text = text
        self.priority = priority


module.aggregate(Note, read_permission="notes:read")


class CreateNote(BaseModel):
    text: str
    priority: str = "normal"


@module.command(Note, "create", permission="notes:write", creates=True)
def create(ctx, payload: CreateNote) -> Note:
    return Note(text=payload.text, priority=payload.priority)


md = MetaData()
notes_table = Table(
    "notes_notes", md, Column("id", String(36), primary_key=True), Column("text", String), Column("priority", String)
)


class NotesProjection(Projection):
    name = "notes.notes"
    metadata = md

    def handle(self, conn, ev):
        if ev.event_type == "notes.Note.Created":
            conn.execute(
                insert(notes_table).values(id=ev.aggregate_id, text=ev.data["text"], priority=ev.data["priority"])
            )


module.projection(NotesProjection())
