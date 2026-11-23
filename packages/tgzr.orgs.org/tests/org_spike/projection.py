"""Spike projection: a queryable ``spike_tasks`` table built from Task events."""

from __future__ import annotations

from sqlalchemy import Boolean, Column, Connection, Integer, MetaData, String, Table, insert, update
from tgzr.orgs.eventstore import StoredEvent
from tgzr.orgs.org.projections import Projection

metadata = MetaData()
tasks_table = Table(
    "spike_tasks",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("title", String, nullable=False),
    Column("done", Boolean, nullable=False),
    Column("version", Integer, nullable=False),
    Column("updated_by", String, nullable=False),
)


class TasksProjection(Projection):
    name = "spike.tasks"
    metadata = metadata

    def __init__(self, fail_on: set[int] | None = None):
        # Test hook: raise while handling these positions.
        self.fail_on = fail_on or set()

    def handle(self, conn: Connection, event: StoredEvent) -> None:
        if event.position in self.fail_on:
            raise RuntimeError(f"injected failure at position {event.position}")
        t = tasks_table
        common = {"version": event.aggregate_version, "updated_by": event.actor}
        match event.event_type:
            case "spike.Task.Created":
                conn.execute(insert(t).values(id=event.aggregate_id, title=event.data["title"], done=False, **common))
            case "spike.Task.Renamed":
                conn.execute(update(t).where(t.c.id == event.aggregate_id).values(title=event.data["title"], **common))
            case "spike.Task.Completed":
                conn.execute(update(t).where(t.c.id == event.aggregate_id).values(done=True, **common))
            case _:
                pass  # not ours
