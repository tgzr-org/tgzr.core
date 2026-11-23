"""Fixture module 'notes', release 1.0.0 (used to test upgrades)."""

from pathlib import Path

from pydantic import BaseModel
from sqlalchemy import Column, MetaData, String, Table, insert
from tgzr.orgs.org.modules import Module, OrgAggregate, Projection, event

module = Module("notes", "1.0.0", publisher="platform", migrations=Path(__file__).parent / "migrations")


class Note(OrgAggregate):
    TOPIC = "notes.Note"

    class Created(OrgAggregate.Created):
        TOPIC = "notes.Note.Created"
        text: str

    @event(Created)
    def __init__(self, text: str) -> None:
        self.text = text


module.aggregate(Note, read_permission="notes:read")


class CreateNote(BaseModel):
    text: str


@module.command(Note, "create", permission="notes:write", creates=True)
def create(ctx, payload: CreateNote) -> Note:
    return Note(text=payload.text)


md = MetaData()
notes_table = Table("notes_notes", md, Column("id", String(36), primary_key=True), Column("text", String))


class NotesProjection(Projection):
    name = "notes.notes"
    metadata = md

    def handle(self, conn, ev):
        if ev.event_type == "notes.Note.Created":
            conn.execute(insert(notes_table).values(id=ev.aggregate_id, text=ev.data["text"]))


module.projection(NotesProjection())
