"""Module projections on the generic log follower (V3-D6).

The module-facing :class:`Projection` keeps its module API 1 shape (``name``,
``metadata``, ``holds_personal_data``, ``handle(conn, event)``). Each one runs
as a :class:`tgzr.orgs.eventstore.Projection` follower: a batch of events is
applied to the projection's tables and its checkpoint advanced in ONE
transaction, so a restart resumes exactly where it stopped.

New in V3:

- ``event_types``: when set, only these events are read (the filter runs in
  SQL), instead of every event of the log;
- ``on_failure``: ``"halt"`` (default) stops the projection on a poison event
  until an admin acts; ``"park"`` moves the event to ``dead_letters`` and
  continues, for projections where skipping an event is acceptable.

Rebuild empties the projection's tables (their schema belongs to the module's
Alembic migrations, so they are not dropped), resets the checkpoint to 0 and
replays the log (D14).
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable
from typing import Any, ClassVar, Literal

from sqlalchemy import Connection, MetaData, delete
from tgzr.orgs.eventstore import EventFilter, FollowerScheduler, StoredEvent
from tgzr.orgs.eventstore import Projection as FollowerProjection
from tgzr.orgs.eventstore.schema import followers as projection_positions

__all__ = [
    "ModuleProjectionFollower",
    "Projection",
    "ProjectionLagging",
    "ProjectionManager",
    "ProjectionRebuilding",
    "projection_positions",
]


class ProjectionLagging(Exception):
    """A projection did not reach the requested position in time (D17: 503)."""


class ProjectionRebuilding(Exception):
    """A projection is being rebuilt (D17: 503 ``projection_rebuilding``)."""


class Projection(ABC):
    """Subclass, set ``name`` (``<ns>.<name>``) and ``metadata`` (tables
    ``<ns>_*``), and implement :meth:`handle`."""

    name: ClassVar[str]
    metadata: ClassVar[MetaData]
    # Erasure rebuilds projections that may hold personal data.
    holds_personal_data: ClassVar[bool] = False
    # V3: read only these event types (SQL filter); empty reads every event.
    event_types: ClassVar[frozenset[str]] = frozenset()
    # V3: what a poison event does (event-store.md, "Failure handling").
    on_failure: ClassVar[Literal["halt", "park"]] = "halt"

    @abstractmethod
    def handle(self, conn: Connection, event: StoredEvent) -> None:
        """Apply one event using ``conn``. Must not commit."""


class ModuleProjectionFollower(FollowerProjection):
    """Runs a module :class:`Projection` as a log follower."""

    def __init__(self, projection: Projection, batch_size: int = 100):
        self.projection = projection
        self.name = projection.name
        self.holds_personal_data = projection.holds_personal_data
        self.on_failure = projection.on_failure
        self.filter = EventFilter.of(event_types=projection.event_types)
        self.batch_size = batch_size

    def handle(self, tx: Connection, events: Any) -> None:
        for ev in events:
            self.projection.handle(tx, ev)

    def reset(self, conn: Connection) -> None:
        for table in reversed(self.projection.metadata.sorted_tables):
            conn.execute(delete(table))


class _Handle:
    """One follower seen through the V2 runner interface (org code, CLI, tests)."""

    def __init__(self, scheduler: FollowerScheduler, name: str):
        self._scheduler = scheduler
        self.name = name
        self.on_advance: list[Callable[[int], None]] = []

    @property
    def follower(self) -> Any:
        return self._scheduler.get(self.name)

    def position(self) -> int:
        return self._scheduler.status()[self.name]["position"]

    def rebuild(self) -> None:
        self._scheduler.rebuild(self.name)

    def catch_up(self) -> None:
        self._scheduler.run_until_idle()

    def wait_for(self, position: int, timeout: float = 2.0) -> bool:
        return self._scheduler.wait_for(self.name, position, timeout)

    @property
    def last_error(self) -> str | None:
        return self._scheduler.status()[self.name]["last_error"]


class ProjectionManager:
    """The followers of one kind, through the V2 manager interface."""

    def __init__(self, scheduler: FollowerScheduler, names: Iterable[str]):
        self.scheduler = scheduler
        self.runners: dict[str, _Handle] = {n: _Handle(scheduler, n) for n in names}
        scheduler.on_advance.append(self._advanced)

    def _advanced(self, name: str, position: int) -> None:
        handle = self.runners.get(name)
        if handle is None:
            return
        for listener in handle.on_advance:
            listener(position)

    def get(self, name: str) -> _Handle:
        return self.runners[name]

    def catch_up(self) -> None:
        self.scheduler.run_until_idle()

    def wait_for(self, names: Iterable[str], position: int, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        for n in names:
            if self.scheduler.is_rebuilding(n):
                raise ProjectionRebuilding(f"projection {n} is being rebuilt")
            if not self.scheduler.wait_for(n, position, max(0.0, deadline - time.monotonic())):
                return False
        return True

    def status(self) -> dict[str, Any]:
        everything = self.scheduler.status()
        return {n: everything[n] for n in self.runners}
