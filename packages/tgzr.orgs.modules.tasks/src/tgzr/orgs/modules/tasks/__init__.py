"""tasks: tasks assigned to people from the directory module.

Builds on ``directory`` the way the spec intends (rule 1): it never commands
directory aggregates; it reads directory events into its own projection
(assignee names) and reacts to ``directory.Person.Archived`` by unassigning
that person's open tasks with its own commands.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field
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

from ._version import __version__

module = Module(
    namespace="tasks",
    version=__version__,  # from the git tag (hatch-vcs)
    publisher="platform",
    org_api=">=1,<2",
    description="Tasks assigned to directory people",
    migrations=Path(__file__).parent / "migrations",
    requires=("directory",),
)


class Task(OrgAggregate):
    TOPIC = "tasks.Task"

    class Created(OrgAggregate.Created):
        TOPIC = "tasks.Task.Created"
        title: str

    class Renamed(OrgAggregate.Event):
        TOPIC = "tasks.Task.Renamed"
        title: str

    class Assigned(OrgAggregate.Event):
        TOPIC = "tasks.Task.Assigned"
        person_id: str

    class Unassigned(OrgAggregate.Event):
        TOPIC = "tasks.Task.Unassigned"
        reason: str

    class Completed(OrgAggregate.Event):
        TOPIC = "tasks.Task.Completed"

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


class CreateTask(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    assignee_id: str | None = None


class RenameTask(BaseModel):
    title: str = Field(min_length=1, max_length=500)


class AssignTask(BaseModel):
    person_id: str


class UnassignTask(BaseModel):
    reason: str = "manual"


def _check_assignable(ctx: CommandCtx, person_id: str) -> None:
    # Read our own projection of directory people (never directory's tables).
    with ctx.module.read_connection() as conn:
        row = conn.execute(select(task_people).where(task_people.c.person_id == person_id)).first()
    if row is None:
        raise CommandRejected(f"unknown person {person_id}")
    if row.archived:
        raise CommandRejected(f"person {person_id} is archived")


@module.command(Task, "create", permission="tasks:write", creates=True)
def create(ctx: CommandCtx, payload: CreateTask) -> Task:
    """Create a task, optionally assigned."""
    if payload.assignee_id:
        _check_assignable(ctx, payload.assignee_id)
    task = Task(title=payload.title)
    if payload.assignee_id:
        task._assign(person_id=payload.assignee_id)
    return task


@module.command(Task, "rename", permission="tasks:write")
def rename(ctx: CommandCtx, task: Task, payload: RenameTask) -> None:
    if payload.title != task.title:
        task._rename(title=payload.title)


@module.command(Task, "assign", permission="tasks:write")
def assign(ctx: CommandCtx, task: Task, payload: AssignTask) -> None:
    if task.done:
        raise CommandRejected("task is done")
    _check_assignable(ctx, payload.person_id)
    if task.assignee != payload.person_id:
        task._assign(person_id=payload.person_id)


@module.command(Task, "unassign", permission="tasks:write")
def unassign(ctx: CommandCtx, task: Task, payload: UnassignTask) -> None:
    if task.assignee is not None:  # idempotent
        task._unassign(reason=payload.reason)


@module.command(Task, "complete", permission="tasks:write")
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


@module.query("board", permission="tasks:read")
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
        raise TimeoutError("tasks.board did not catch up")  # retried by the runner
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
