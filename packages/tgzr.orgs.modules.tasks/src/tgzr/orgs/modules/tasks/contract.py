"""The tasks module's contract (V3-D10): events, models and typed handles.

Imports only pydantic and ``tgzr.orgs.contract``: NiceApps, reactors and DCC
plugins depend on ``tgzr.orgs.modules.tasks`` (without the ``[org]`` extra)
and call the module typed::

    from tgzr.orgs.modules.tasks import contract as tasks

    result = session.command(tasks.create_task, tasks.CreateTask(title="Layout"))
    rows = session.query(tasks.board, tasks.BoardParams())   # -> list[TaskRow]
"""

from __future__ import annotations

from pydantic import BaseModel, Field
from tgzr.orgs.contract import CommandRef, DomainEvent, NoPayload, QueryRef

__all__ = [
    "AssignTask",
    "BoardParams",
    "CreateTask",
    "NoPayload",
    "RenameTask",
    "TaskAssigned",
    "TaskCompleted",
    "TaskCreated",
    "TaskRenamed",
    "TaskRow",
    "TaskUnassigned",
    "UnassignTask",
    "assign_task",
    "board",
    "complete_task",
    "create_task",
    "rename_task",
    "unassign_task",
]

# -- events (public API, JSON Schemas in schemas/events/) ----------------------------------


class TaskCreated(DomainEvent):
    TOPIC = "tasks.Task.Created"
    title: str


class TaskRenamed(DomainEvent):
    TOPIC = "tasks.Task.Renamed"
    title: str


class TaskAssigned(DomainEvent):
    TOPIC = "tasks.Task.Assigned"
    person_id: str


class TaskUnassigned(DomainEvent):
    TOPIC = "tasks.Task.Unassigned"
    reason: str


class TaskCompleted(DomainEvent):
    TOPIC = "tasks.Task.Completed"


# -- commands ----------------------------------------------------------------------------


class CreateTask(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    assignee_id: str | None = None


class RenameTask(BaseModel):
    title: str = Field(min_length=1, max_length=500)


class AssignTask(BaseModel):
    person_id: str


class UnassignTask(BaseModel):
    reason: str = "manual"


create_task = CommandRef[CreateTask]("tasks.Task.create", creates=True)
rename_task = CommandRef[RenameTask]("tasks.Task.rename")
assign_task = CommandRef[AssignTask]("tasks.Task.assign")
unassign_task = CommandRef[UnassignTask]("tasks.Task.unassign")
complete_task = CommandRef[NoPayload]("tasks.Task.complete")

# -- queries -----------------------------------------------------------------------------


class TaskRow(BaseModel):
    id: str
    title: str
    done: bool
    assignee_id: str | None
    assignee_name: str | None
    version: int


class BoardParams(BaseModel):
    assignee_id: str | None = None
    include_done: bool = False


board = QueryRef[BoardParams, list[TaskRow]]("tasks.board")
