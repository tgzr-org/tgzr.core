"""tasks, org side (needs ``tgzr.orgs.modules.tasks[org]``).

Builds on ``directory`` the way the spec intends (rule 1): it never commands
directory aggregates; it reads directory events into its own projection
(assignee names) and reacts to ``directory.Person.Archived`` by unassigning
that person's open tasks with its own commands. Commands and queries are
bound to the contract's handles (module API 2), so their names and models
cannot drift.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import Boolean, Column, Integer, MetaData, String, Table, delete, insert, select, update
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    Module,
    NoPayload,
    OrgAggregate,
    Projection,
    QueryCtx,
    ReactionCtx,
    StoredEvent,
    event,
)

from . import contract
from ._version import __version__
from .contract import AssignTask, BoardParams, CreateTask, RenameTask, TaskRow, UnassignTask

module = Module(
    namespace="tasks",
    version=__version__,  # the lockstep version (V3-D3)
    publisher="platform",
    org_api=">=2,<3",
    description="Tasks assigned to directory people",
    migrations=Path(__file__).parent / "migrations",
    requires=("directory",),
)


class Task(OrgAggregate):
    TOPIC = "tasks.Task"

    Created = contract.TaskCreated
    Renamed = contract.TaskRenamed
    Assigned = contract.TaskAssigned
    Unassigned = contract.TaskUnassigned
    Completed = contract.TaskCompleted

    @event(Created)
    def __init__(self, title: str) -> None:
        self.title = title
        self.assignee: str | None = None
        self.done = False

    @event(Renamed)
    def _rename(self, title: str) -> None:
        self.title = title

    @event(Assigned)
    def _assign(self, person_id: str) -> None:
        self.assignee = person_id

    @event(Unassigned)
    def _unassign(self, reason: str) -> None:
        self.assignee = None

    @event(Completed)
    def _complete(self) -> None:
        self.done = True


module.aggregate(Task, read_permission="tasks:read")


# -- commands ---------------------------------------------------------------------


def _check_assignable(ctx: CommandCtx, person_id: str) -> None:
    # Read our own projection of directory people (never directory's tables).
    with ctx.module.read_connection() as conn:
        row = conn.execute(select(task_people).where(task_people.c.person_id == person_id)).first()
    if row is None:
        raise CommandRejected(f"unknown person {person_id}")
    if row.archived:
        raise CommandRejected(f"person {person_id} is archived")


@module.command(contract.create_task, aggregate=Task, permission="tasks:write")
def create(ctx: CommandCtx, payload: CreateTask) -> Task:
    """Create a task, optionally assigned."""
    if payload.assignee_id:
        _check_assignable(ctx, payload.assignee_id)
    task = Task(title=payload.title)
    if payload.assignee_id:
        task._assign(person_id=payload.assignee_id)
    return task


@module.command(contract.rename_task, aggregate=Task, permission="tasks:write")
def rename(ctx: CommandCtx, task: Task, payload: RenameTask) -> None:
    if payload.title != task.title:
        task._rename(title=payload.title)


@module.command(contract.assign_task, aggregate=Task, permission="tasks:write")
def assign(ctx: CommandCtx, task: Task, payload: AssignTask) -> None:
    if task.done:
        raise CommandRejected("task is done")
    _check_assignable(ctx, payload.person_id)
    if task.assignee != payload.person_id:
        task._assign(person_id=payload.person_id)


@module.command(contract.unassign_task, aggregate=Task, permission="tasks:write")
def unassign(ctx: CommandCtx, task: Task, payload: UnassignTask) -> None:
    if task.assignee is not None:  # idempotent
        task._unassign(reason=payload.reason)


@module.command(contract.complete_task, aggregate=Task, permission="tasks:write")
def complete(ctx: CommandCtx, task: Task, payload: NoPayload) -> None:
    if not task.done:
        task._complete()


# -- projection: tasks + our own view of directory people -------------------------

metadata = MetaData()
tasks_table = Table(
    "tasks_tasks",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("title", String, nullable=False),
    Column("done", Boolean, nullable=False),
    Column("assignee_id", String(36), nullable=True),
    Column("version", Integer, nullable=False),
)
task_people = Table(
    "tasks_people",
    metadata,
    Column("person_id", String(36), primary_key=True),
    Column("name", String, nullable=True),
    Column("archived", Boolean, nullable=False),
)


class BoardProjection(Projection):
    name = "tasks.board"
    metadata = metadata
    holds_personal_data = True  # copies people's names
    event_types = frozenset(
        {
            "tasks.Task.Created",
            "tasks.Task.Renamed",
            "tasks.Task.Assigned",
            "tasks.Task.Unassigned",
            "tasks.Task.Completed",
            "directory.Person.Registered",
            "directory.Person.Renamed",
            "directory.Person.Archived",
        }
    )

    def handle(self, conn, ev: StoredEvent) -> None:
        t, p = tasks_table, task_people
        v = {"version": ev.aggregate_version}
        match ev.event_type:
            case "tasks.Task.Created":
                conn.execute(insert(t).values(id=ev.aggregate_id, title=ev.data["title"], done=False, **v))
            case "tasks.Task.Renamed":
                conn.execute(update(t).where(t.c.id == ev.aggregate_id).values(title=ev.data["title"], **v))
            case "tasks.Task.Assigned":
                conn.execute(update(t).where(t.c.id == ev.aggregate_id).values(assignee_id=ev.data["person_id"], **v))
            case "tasks.Task.Unassigned":
                conn.execute(update(t).where(t.c.id == ev.aggregate_id).values(assignee_id=None, **v))
            case "tasks.Task.Completed":
                conn.execute(update(t).where(t.c.id == ev.aggregate_id).values(done=True, **v))
            # Building on the directory module's public events:
            case "directory.Person.Registered":
                conn.execute(delete(p).where(p.c.person_id == ev.aggregate_id))
                conn.execute(insert(p).values(person_id=ev.aggregate_id, name=ev.data["name"], archived=False))
            case "directory.Person.Renamed":
                conn.execute(update(p).where(p.c.person_id == ev.aggregate_id).values(name=ev.data["name"]))
            case "directory.Person.Archived":
                conn.execute(update(p).where(p.c.person_id == ev.aggregate_id).values(archived=True))


module.projection(BoardProjection())


@module.query(contract.board, permission="tasks:read")
def board(ctx: QueryCtx, params: BoardParams) -> list[TaskRow]:
    """Tasks with their assignee's name (null if unassigned or erased)."""
    t, p = tasks_table, task_people
    q = (
        select(t, p.c.name.label("assignee_name"))
        .select_from(t.outerjoin(p, t.c.assignee_id == p.c.person_id))
        .order_by(t.c.title, t.c.id)
    )
    if params.assignee_id:
        q = q.where(t.c.assignee_id == params.assignee_id)
    if not params.include_done:
        q = q.where(t.c.done.is_(False))
    return [TaskRow.model_validate(r._mapping) for r in ctx.conn.execute(q)]


# -- reaction ---------------------------------------------------------------------


@module.reaction("directory.Person.Archived")
def unassign_archived_person(ctx: ReactionCtx, ev: StoredEvent) -> None:
    """When a person is archived, unassign their open tasks."""
    if not ctx.module.wait_for_projection("tasks.board", ev.position, timeout=30):
        raise TimeoutError("tasks.board did not catch up")  # retried, then parked
    with ctx.module.read_connection() as conn:
        ids = [
            r.id
            for r in conn.execute(
                select(tasks_table.c.id).where(
                    tasks_table.c.assignee_id == ev.aggregate_id, tasks_table.c.done.is_(False)
                )
            )
        ]
    for task_id in ids:
        ctx.dispatch("tasks.Task", "unassign", {"reason": "assignee archived"}, aggregate_id=task_id)
