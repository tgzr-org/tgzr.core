"""Values only one live aggregate may have, such as names (module API 3.2).

A projection follows the log: it may be a moment late, or halted. A command that only looks there
before it creates something can miss a creation made just before, and a unique index of the table then
halts the projection. A :class:`UniqueValue` says which events take and free a value, so that:

* ``ctx.holder_of(NAMES, name)``, in a command, reads the table, then the events it has not seen. The
  command is saved only while the answer is still true, else its handler runs again;
* ``NAMES.other(conn, name, ev.stream_id)``, in the projection, tells that a log written before this
  protection gives the value to two aggregates: the projection leaves the later one out.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import Any

from sqlalchemy import Column, ColumnElement, Connection, select
from tgzr.orgs.contract.events import DomainEvent
from tgzr.orgs.eventstore import EventFilter, OrgAggregate, StoredEvent
from tgzr.orgs.eventstore.schema import followers

__all__ = ["UniqueValue"]


def _topics(event_types: Iterable[str | type[DomainEvent]]) -> frozenset[str]:
    return frozenset(e if isinstance(e, str) else e.TOPIC for e in event_types)


class UniqueValue:
    """A value held by one aggregate at a time, in ``column`` of ``projection``'s table::

        NAMES = UniqueValue(
            tickets_table.c.name,
            projection="tickets.view",
            taken_by=[Ticket.Opened, Ticket.Renamed],
            freed_by=[Ticket.Deleted],
        )

    * ``taken_by``: the events giving an aggregate a value, in their field ``field`` (default: the
      column's name). Another value than before frees the one before.
    * ``freed_by``: the events after which the aggregate holds nothing.
    * ``live``: which rows count, when the table keeps the others (``t.c.state != "removed"``).
    * ``id_column``: the aggregate's id in the table (default: its column ``id``).
    """

    def __init__(
        self,
        column: Column[Any],
        *,
        projection: str,
        taken_by: Iterable[str | type[DomainEvent]],
        freed_by: Iterable[str | type[DomainEvent]] = (),
        field: str | None = None,
        live: ColumnElement[bool] | None = None,
        id_column: Column[Any] | None = None,
    ) -> None:
        self.column = column
        self.projection = projection
        self.taken_by = _topics(taken_by)
        self.freed_by = _topics(freed_by)
        if not self.taken_by:
            raise ValueError("taken_by: name the events that take the value")
        self.field = field or column.name
        self.live = live
        self.id_column = column.table.c.id if id_column is None else id_column
        self.events = EventFilter(event_types=self.taken_by | self.freed_by)

    def _rows(self, value: Any) -> list[ColumnElement[bool]]:
        rows: list[ColumnElement[bool]] = [self.column == value]
        return rows if self.live is None else [*rows, self.live]

    # -- in the projection -------------------------------------------------------------------

    def other(self, conn: Connection, value: Any, aggregate_id: str) -> str | None:
        """Another aggregate of the table holding ``value``, or None. The one it names came first."""
        stmt = select(self.id_column).where(*self._rows(value), self.id_column != aggregate_id).limit(1)
        return conn.execute(stmt).scalar_one_or_none()

    # -- in a command (through ctx.holder_of) ------------------------------------------------

    def projected(self, conn: Connection, value: Any) -> tuple[list[str], int]:
        """Who holds ``value`` in the table, and the log position the table stands for. One
        statement: a rebuild that starts meanwhile cannot come between the two."""
        position = select(followers.c.position).where(followers.c.name == self.projection).scalar_subquery()
        one = select(position.label("position")).subquery()
        held = select(self.id_column.label("id")).where(*self._rows(value)).subquery()
        rows = conn.execute(select(one.c.position, held.c.id).select_from(one.outerjoin(held, held.c.id.is_not(None))))
        found = rows.all()
        return [r.id for r in found if r.id is not None], int(found[0].position or 0)

    def followed(
        self,
        held: list[str],
        after: int,
        read_events: Callable[..., Sequence[StoredEvent]],
        value: Any,
        pending: Iterable[OrgAggregate] = (),
    ) -> tuple[str | None, int]:
        """The holder once the events after ``after`` are counted, then those of the ``pending``
        aggregates (not saved yet); and the log position this stands for."""
        held = list(held)

        def count(event_type: str, stream_id: str, taken: Any) -> None:
            if event_type in self.taken_by and taken == value:
                if not held:  # the first one keeps it, as in the projection: one left out never gets it
                    held.append(stream_id)
            elif event_type in self.events.event_types and stream_id in held:
                held.remove(stream_id)

        while batch := read_events(after=after, limit=500, filter=self.events):
            for ev in batch:
                count(ev.event_type, ev.stream_id, ev.data.get(self.field))
            after = batch[-1].position
        for agg in pending:
            for ev in agg.pending_events:
                count(type(ev).TOPIC, agg.id, getattr(ev, self.field, None))
        return (held[0] if held else None), after
