"""tasks, org side (needs ``tgzr.orgs.modules.tasks[org]``).

Tasks are ``task`` entities. This module owns the ``tasks.Assignment`` entity
extension (V3-D15): an aggregate keyed by the task entity's id, holding the
assignee and whether the task is done. It never commands entities or directory
aggregates (D25): it reads their public events and tables, and reacts to
``directory.Person.Archived`` by unassigning that person's open tasks with its
own commands. Permissions are checked on the task entity (``on=entity_on``).
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import Boolean, Column, Integer, MetaData, String, Table, and_, delete, func, insert, select, update
from tgzr.orgs.org.builtin.entities import entity_on
from tgzr.orgs.org.builtin.entities import tree as entities_tree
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
from .contract import AssignTask, BoardParams, TaskRow, UnassignTask

TASK_TYPE = "task"

module = Module(
    namespace="tasks",
    version=__version__,  # the lockstep version (V3-D3)
    publisher="platform",
    org_api=">=2,<3",
    description="Assignments of task entities to directory people",
    migrations=Path(__file__).parent / "migrations",
    requires=("directory",),
    permissions={
        "tasks:read": {"entity": "viewer", "org": "member"},
        "tasks:write": {"entity": "contributor", "org": "admin"},
    },
)


class Assignment(OrgAggregate):
    """The ``tasks`` extension of a ``task`` entity (stream id = the entity's id)."""

    TOPIC = "tasks.Assignment"
    # Defaults of an extension that has no events yet (OrgAggregate.blank).
    assignee: str | None = None
    done: bool = False

    Assigned = contract.TaskAssigned
    Unassigned = contract.TaskUnassigned
    Completed = contract.TaskCompleted
    Reopened = contract.TaskReopened

    def access_object(self) -> str:
        return f"entity:{self.id}"

    @event(Assigned)
    def _assign(self, person_id: str) -> None:
        self.assignee = person_id

    @event(Unassigned)
    def _unassign(self, reason: str) -> None:
        self.assignee = None

    @event(Completed)
    def _complete(self) -> None:
        self.done = True

    @event(Reopened)
    def _reopen(self) -> None:
        self.done = False


module.aggregate(Assignment, read_permission="tasks:read")


# -- commands ---------------------------------------------------------------------


def _check_assignable(ctx: CommandCtx, person_id: str) -> None:
    # Read our own projection of directory people (never directory's tables).
    with ctx.module.read_connection() as conn:
        row = conn.execute(select(task_people).where(task_people.c.person_id == person_id)).first()
    if row is None:
        raise CommandRejected(f"unknown person {person_id}")
    if row.archived:
        raise CommandRejected(f"person {person_id} is archived")


@module.command(contract.assign_task, aggregate=Assignment, permission="tasks:write", on=entity_on, extends=TASK_TYPE)
def assign(ctx: CommandCtx, task: Assignment, payload: AssignTask) -> None:
    """Assign a task entity to a person."""
    if task.done:
        raise CommandRejected("task is done")
    _check_assignable(ctx, payload.person_id)
    if task.assignee != payload.person_id:
        task._assign(person_id=payload.person_id)


@module.command(contract.unassign_task, aggregate=Assignment, permission="tasks:write", on=entity_on, extends=TASK_TYPE)
def unassign(ctx: CommandCtx, task: Assignment, payload: UnassignTask) -> None:
    if task.assignee is not None:  # idempotent
        task._unassign(reason=payload.reason)


@module.command(contract.complete_task, aggregate=Assignment, permission="tasks:write", on=entity_on, extends=TASK_TYPE)
def complete(ctx: CommandCtx, task: Assignment, payload: NoPayload) -> None:
    if not task.done:
        task._complete()


@module.command(contract.reopen_task, aggregate=Assignment, permission="tasks:write", on=entity_on, extends=TASK_TYPE)
def reopen(ctx: CommandCtx, task: Assignment, payload: NoPayload) -> None:
    if task.done:
        task._reopen()


# -- projection: assignments + our own view of directory people --------------------------

metadata = MetaData()
assignments = Table(
    "tasks_assignments",
    metadata,
    Column("task_id", String(36), primary_key=True),
    Column("done", Boolean, nullable=False),
    Column("assignee_id", String(36), nullable=True, index=True),
    Column("version", Integer, nullable=False),
)
task_people = Table(
    "tasks_people",
    metadata,
    Column("person_id", String(36), primary_key=True),
    Column("name", String, nullable=True),
    Column("archived", Boolean, nullable=False),
    Column("member_id", String(64), nullable=True, index=True),  # the org member this person is
)


class BoardProjection(Projection):
    name = "tasks.board"
    metadata = metadata
    holds_personal_data = True  # copies people's names
    event_types = frozenset(
        {
            "tasks.Assignment.Assigned",
            "tasks.Assignment.Unassigned",
            "tasks.Assignment.Completed",
            "tasks.Assignment.Reopened",
            "directory.Person.Registered",
            "directory.Person.Renamed",
            "directory.Person.Archived",
            "directory.Person.LinkedToMember",
        }
    )

    def handle(self, conn, ev: StoredEvent) -> None:
        a, p = assignments, task_people
        v = ev.aggregate_version
        if ev.event_type.startswith("tasks.Assignment.") and v == 1:
            conn.execute(insert(a).values(task_id=ev.aggregate_id, done=False, assignee_id=None, version=0))
        row = a.c.task_id == ev.aggregate_id
        match ev.event_type:
            case "tasks.Assignment.Assigned":
                conn.execute(update(a).where(row).values(assignee_id=ev.data["person_id"], version=v))
            case "tasks.Assignment.Unassigned":
                conn.execute(update(a).where(row).values(assignee_id=None, version=v))
            case "tasks.Assignment.Completed":
                conn.execute(update(a).where(row).values(done=True, version=v))
            case "tasks.Assignment.Reopened":
                conn.execute(update(a).where(row).values(done=False, version=v))
            # Building on the directory module's public events:
            case "directory.Person.Registered":
                conn.execute(delete(p).where(p.c.person_id == ev.aggregate_id))
                conn.execute(
                    insert(p).values(
                        person_id=ev.aggregate_id,
                        name=ev.data["name"],
                        archived=False,
                        member_id=ev.data.get("member_id"),
                    )
                )
            case "directory.Person.LinkedToMember":
                conn.execute(
                    update(p).where(p.c.person_id == ev.aggregate_id).values(member_id=ev.data["member_id"])
                )
            case "directory.Person.Renamed":
                conn.execute(update(p).where(p.c.person_id == ev.aggregate_id).values(name=ev.data["name"]))
            case "directory.Person.Archived":
                conn.execute(update(p).where(p.c.person_id == ev.aggregate_id).values(archived=True))


module.projection(BoardProjection())


def _attention(ctx: QueryCtx) -> int:
    """Open tasks assigned to the caller (through their directory person)."""
    org = getattr(ctx.module, "_org", None)
    member = org.member_book.by_identity(ctx.principal.issuer, ctx.principal.subject) if org else None
    if member is None:
        return 0
    a, p = assignments, task_people
    q = (
        select(func.count())
        .select_from(a.join(p, p.c.person_id == a.c.assignee_id))
        .where(p.c.member_id == member.id, a.c.done.is_(False))
    )
    return int(ctx.conn.execute(q).scalar_one())


module.attention = _attention


@module.query(contract.board, permission="tasks:read", projections=("tasks.board", "entities.tree"))
def board(ctx: QueryCtx, params: BoardParams) -> list[TaskRow]:
    """Task entities with their assignment (the tasks the caller may read)."""
    t, a, p = entities_tree, assignments, task_people
    q = (
        select(
            t.c.id,
            t.c.code,
            t.c.name,
            t.c.parent_id,
            a.c.done,
            a.c.assignee_id,
            p.c.name.label("assignee_name"),
        )
        .select_from(t.outerjoin(a, a.c.task_id == t.c.id).outerjoin(p, p.c.person_id == a.c.assignee_id))
        .where(and_(t.c.type == TASK_TYPE, t.c.archived.is_(False)))
        .order_by(t.c.code, t.c.id)
    )
    q = q.where(ctx.visible(t.c.id, "tasks:read"))
    if params.parent_id:
        q = q.where(t.c.parent_id == params.parent_id)
    if params.assignee_id:
        q = q.where(a.c.assignee_id == params.assignee_id)
    if not params.include_done:
        q = q.where(a.c.done.is_not(True))
    rows = []
    for r in ctx.conn.execute(q):
        d = dict(r._mapping)
        d["done"] = bool(d["done"])
        rows.append(TaskRow.model_validate(d))
    return rows


# -- reaction ---------------------------------------------------------------------


@module.reaction("directory.Person.Archived")
def unassign_archived_person(ctx: ReactionCtx, ev: StoredEvent) -> None:
    """When a person is archived, unassign their open tasks."""
    if not ctx.module.wait_for_projection("tasks.board", ev.position, timeout=30):
        raise TimeoutError("tasks.board did not catch up")  # retried, then parked
    with ctx.module.read_connection() as conn:
        ids = [
            r.task_id
            for r in conn.execute(
                select(assignments.c.task_id).where(
                    assignments.c.assignee_id == ev.aggregate_id, assignments.c.done.is_(False)
                )
            )
        ]
    for task_id in ids:
        ctx.dispatch("tasks.Assignment", "unassign", {"reason": "assignee archived"}, aggregate_id=task_id)
