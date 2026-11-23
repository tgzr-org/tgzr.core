"""The tasks module's contract (V3-D10): events, models and typed handles.

Tasks are ``task`` **entities** (created, named and moved through the
``entities`` builtin). This module adds the ``tasks.Assignment`` entity
extension (V3-D15): who the task is assigned to, and whether it is done,
keyed by the task entity's id. Imports only pydantic and ``tgzr.orgs.contract``::

    from tgzr.orgs.contract.builtins import entities
    from tgzr.orgs.modules.tasks import contract as tasks

    task = session.command(entities.create_entity, entities.CreateEntity(type="task", code="layout", parent_id=project))
    session.command(tasks.assign_task, tasks.AssignTask(person_id=ada), aggregate_id=task.aggregate_id)
    rows = session.query(tasks.board, tasks.BoardParams())   # -> list[TaskRow]
"""

from __future__ import annotations

from pydantic import BaseModel
from tgzr.orgs.contract import CommandRef, DomainEvent, NoPayload, QueryRef

__all__ = [
    "AssignTask",
    "BoardParams",
    "NoPayload",
    "TaskAssigned",
    "TaskCompleted",
    "TaskReopened",
    "TaskRow",
    "TaskUnassigned",
    "UnassignTask",
    "assign_task",
    "board",
    "complete_task",
    "reopen_task",
    "unassign_task",
]

# -- events (stream: tasks.Assignment, id = the task entity's id) ----------------------------


class TaskAssigned(DomainEvent):
    TOPIC = "tasks.Assignment.Assigned"
    person_id: str


class TaskUnassigned(DomainEvent):
    TOPIC = "tasks.Assignment.Unassigned"
    reason: str


class TaskCompleted(DomainEvent):
    TOPIC = "tasks.Assignment.Completed"


class TaskReopened(DomainEvent):
    TOPIC = "tasks.Assignment.Reopened"


# -- commands (aggregate_id = the task entity's id) --------------------------------------------


class AssignTask(BaseModel):
    person_id: str


class UnassignTask(BaseModel):
    reason: str = "manual"


assign_task = CommandRef[AssignTask]("tasks.Assignment.assign")
unassign_task = CommandRef[UnassignTask]("tasks.Assignment.unassign")
complete_task = CommandRef[NoPayload]("tasks.Assignment.complete")
reopen_task = CommandRef[NoPayload]("tasks.Assignment.reopen")

# -- queries -----------------------------------------------------------------------------


class TaskRow(BaseModel):
    id: str  # the task entity's id
    code: str
    name: str
    parent_id: str | None
    done: bool
    assignee_id: str | None
    assignee_name: str | None


class BoardParams(BaseModel):
    parent_id: str | None = None  # only the tasks directly under this entity
    assignee_id: str | None = None
    include_done: bool = False


board = QueryRef[BoardParams, list[TaskRow]]("tasks.board")
