"""The three example rules. Replace them with your own.

Each rule receives the event as a :class:`~tgzr.orgs.contract.StoredEvent`
(``position``, ``event_id``, ``event_type``, ``stream_type``, ``stream_id``,
``actor``, ``occurred_at``, ``data``...) and calls the org through ``ctx``:
``ctx.command(...)`` sends a command with an automatic idempotency key,
``ctx.query(...)`` runs a query. Lessons, one per rule:

1. ``onboarding_task``: a reaction across modules, in two commands. Creating
   an entity is not idempotent by itself, but the SDK's idempotency key makes
   a duplicated event create the task only once (the replay answers with the
   first task's id, so the assignment goes to the same task).
2. ``triage``: read a projection *at the event's position* instead of guessing
   from one event, and recognise your own events.
3. ``completion_log``: the smallest rule; listen only.

Tasks are ``task`` entities: the rules create them through the ``entities``
builtin's contract (``from tgzr.orgs.contract.builtins import entities``) and
assign them through the ``tasks`` module's ``tasks.Assignment`` extension
(``from tgzr.orgs.modules.tasks import contract``): the reactor depends on
``tgzr.orgs.modules.tasks`` without its ``[org]`` extra (V3-D10).
"""

from __future__ import annotations

from typing import Any

from tgzr.orgs.contract import ProblemCode, ProblemError, StoredEvent
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.modules.tasks import contract as tasks
from tgzr.orgs.reactors.example.config import Settings
from tgzr.orgs.reactors.sdk import Context, Reactor, Skip

reactor: Reactor[Settings] = Reactor("tgzr.orgs.reactors.example")

TASK_TYPE = "task"


def _board(ctx: Context[Settings], position: int, assignee_id: str | None = None) -> list[dict[str, Any]]:
    """The tasks board (raw rows), as of at least ``position``.

    ``min_position`` is read-your-writes: the org waits until the board's
    projections have processed the log up to ``position`` (or answers
    ``projection_lagging``, which the reactor retries). Without it the query
    could run before the projections have seen the event we are reacting to."""
    params: dict[str, Any] = {"include_done": True}
    if assignee_id is not None:
        params["assignee_id"] = assignee_id
    rows = ctx.query(tasks.board, tasks.BoardParams(**params), min_position=position)
    return [row.model_dump() for row in rows]


def _rejected(e: ProblemError) -> bool:
    return e.code in (ProblemCode.REJECTED, ProblemCode.NOT_FOUND)


# -- 1. onboarding task ---------------------------------------------------------------


@reactor.on("directory.Person.Registered", needs=["directory:read", "entities:write", "tasks:read", "tasks:write"])
def onboarding_task(ctx: Context[Settings], event: StoredEvent) -> None:
    """A new person gets an "Onboard <name>" task entity under ONBOARDING_PROJECT, assigned to them."""
    person_id = event.stream_id
    # Personal data: the name is null if the person was erased since (crypto-shredding).
    name = event.data.get("name") or "new person"
    title = ctx.settings.onboarding_title.format(name=name)

    # Wait until the tasks module has seen the person: 'assign' to a person it
    # does not know yet is rejected.
    _board(ctx, event.position, assignee_id=person_id)

    # 'create' makes a new entity each time it runs. An event can reach us twice
    # (a crash before the checkpoint was saved, a lost response, a replay): the
    # SDK sends the same idempotency key each time, so the org runs it once and
    # replays the first result (the same entity id) afterwards (keys are kept 7 days).
    # The code is derived from the event, so the payload is the same each time.
    task = entities.CreateEntity(
        type=TASK_TYPE, code=f"onboard-{person_id[:8]}", name=title, parent_id=ctx.settings.onboarding_project
    )
    try:
        created = ctx.command(entities.create_entity, task)
        # The first command on a task entity starts its tasks.Assignment stream.
        ctx.command(tasks.assign_task, tasks.AssignTask(person_id=person_id), aggregate_id=created.aggregate_id)
    except ProblemError as e:
        if _rejected(e):  # e.g. an unknown project, or the person was archived in the meantime
            raise Skip(f"entities or tasks refused: {e}") from e
        raise
    if created.replayed:
        ctx.log.info("task %s %r for %s was already created", created.aggregate_id, title, person_id)
    else:
        ctx.log.info("created task %s %r for %s", created.aggregate_id, title, person_id)


# -- 2. auto-assign triage -------------------------------------------------------------


@reactor.on("entities.Entity.Created", needs=["entities:read", "tasks:read", "tasks:write"])
def triage(ctx: Context[Settings], event: StoredEvent) -> None:
    """A task entity that nobody assigned goes to TRIAGE_ASSIGNEE_ID."""
    if event.data.get("type") != TASK_TYPE:
        raise Skip(f"not a task ({event.data.get('type')})")
    assignee = ctx.settings.triage_assignee_id
    if not assignee:
        raise Skip("TRIAGE_ASSIGNEE_ID is not set")
    if event.actor == ctx.actor:
        # Our own tasks (onboarding) are always assigned. Recognising your own
        # events is the general guard against a reactor feeding itself.
        raise Skip("created by this reactor")

    # 'Created' says nothing about the assignment: whoever creates a task usually
    # assigns it right after (a second command, on tasks.Assignment). So don't
    # decide from this event alone, read the board as of (at least) this position.
    task_id = event.stream_id
    rows = [t for t in _board(ctx, event.position) if t["id"] == task_id]
    if not rows:
        raise Skip("task not on the board")
    task = rows[0]
    if task["done"]:
        raise Skip("already done")
    if task["assignee_id"] is not None:
        raise Skip(f"already assigned to {task['assignee_id']}")

    try:
        ctx.command(tasks.assign_task, tasks.AssignTask(person_id=assignee), aggregate_id=task_id)
    except ProblemError as e:
        if _rejected(e):  # unknown or archived triage person: a config problem, but don't block the stream
            ctx.log.error("cannot assign %s to %s: %s", task_id, assignee, e)
            raise Skip(str(e)) from e
        raise
    ctx.log.info("assigned %s %r to %s", task_id, task["code"], assignee)


# -- 3. completion log ----------------------------------------------------------------


@reactor.on("tasks.Assignment.Completed", needs=["tasks:read"])
def completion_log(ctx: Context[Settings], event: StoredEvent) -> None:
    """Listen only: no command."""
    ctx.log.info("task %s completed by %s at %s", event.stream_id, event.actor, event.occurred_at.isoformat())
