"""Spike aggregate: a minimal Task, owned by module ``spike``."""

from __future__ import annotations

from tgzr.orgs.org.domain import OrgAggregate, event

MODULE = "spike"


class Task(OrgAggregate):
    TOPIC = "spike.Task"

    class Created(OrgAggregate.Created):
        TOPIC = "spike.Task.Created"
        title: str

    class Renamed(OrgAggregate.Event):
        TOPIC = "spike.Task.Renamed"
        title: str

    class Completed(OrgAggregate.Event):
        TOPIC = "spike.Task.Completed"

    @event(Created)
    def __init__(self, title: str) -> None:
        self.title = title
        self.done = False

    @event(Renamed)
    def rename(self, title: str) -> None:
        self.title = title

    @event(Completed)
    def complete(self) -> None:
        self.done = True
