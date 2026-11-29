"""jobs, org side (needs ``tgzr.orgs.modules.jobs[org]``; headless-and-farm.md, V3-D27).

* **Aggregate** ``jobs.Job``; its access object is the job's entity
  (``entity:<id>``), so the entity's relations decide (inherited down the tree).
* **Attempt fencing:** ``Started`` records the attempt; a farm command of an
  older attempt (a node that froze and came back) is refused:
  ``stale attempt 2 (current 3)``. A failed job may start again with a higher
  attempt (a farm retry); a completed or cancelled one may not.
* **Throttling:** at most one ``Progressed`` per job per 30 s and one ``Alive``
  (heartbeat) per minute; the others are accepted and dropped.
* **Idempotency keys** on farm commands (``job_id + attempt + seq``) make farm
  retries safe (V3-D7).
* **Job tokens** (V3-D33): ``jobs.token`` gives the submitter a token for the
  job's farm commands (:mod:`.tokens`).
* **The watchdog** (:mod:`.watchdog`) fails jobs whose node went silent, with
  ``reason="lost"``, through ``jobs.lost``.
"""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import JSON, Column, DateTime, Float, Integer, MetaData, String, Table, Text, insert, select, update
from tgzr.orgs.eventstore import EventFilter
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    Module,
    OrgAggregate,
    Projection,
    QueryCtx,
    StoredEvent,
    event,
)

from . import contract
from ._version import __version__
from .contract import (
    FINISHED,
    CancelJob,
    CompleteJob,
    FailJob,
    GetJobParams,
    Heartbeat,
    JobRow,
    JobToken,
    JobTokenParams,
    ListJobsParams,
    LostJobsParams,
    ProgressJob,
    RecordExternalId,
    RecordOutput,
    StartJob,
    SubmitJob,
)

PROGRESS_EVERY = 30.0  # seconds between two Progressed events of a job
ALIVE_EVERY = 60.0  # seconds between two Alive events of a job
MAX_OUTPUTS = 10_000  # outputs one attempt may record (V3-D56)

module = Module(
    namespace="jobs",
    version=__version__,  # the lockstep version (V3-D3)
    publisher="platform",
    org_api=">=2,<3",
    description="Farm-neutral jobs with attempt fencing, job tokens and a watchdog",
    migrations=Path(__file__).parent / "migrations",
    permissions={
        "jobs:read": {"entity": "viewer", "org": ["member", "reactor"]},
        "jobs:submit": {"entity": "contributor", "org": "admin"},
        # farm adapters and the watchdog: a service with org:self#reactor, or a job token
        "jobs:run": {"entity": "contributor", "org": ["admin", "reactor"]},
        "jobs:cancel": {"entity": "contributor", "org": "admin"},
    },
)


def _entity_object(entity_id: str) -> str:
    return f"entity:{entity_id}"


def submit_on(ctx: Any, payload: SubmitJob, aggregate_id: str | None) -> str:
    """``submit`` is checked on the entity the job is for."""
    return _entity_object(payload.entity_id)


def job_on(ctx: Any, payload: Any, aggregate_id: str | None) -> str:
    """The job's entity, read from its ``Submitted`` event (never the projection:
    a farm may start a job right after it was submitted). An unknown job is
    checked on ``org:self``: a refusal does not tell whether it exists."""
    if aggregate_id is None or ctx is None:
        return "org:self"
    found = ctx.module.read_events(
        after=0, limit=1, filter=EventFilter.of(event_types=["jobs.Job.Submitted"], stream_ids=[aggregate_id])
    )
    return _entity_object(str(found[0].data["entity_id"])) if found else "org:self"


class Job(OrgAggregate):
    TOPIC = "jobs.Job"

    entity_id: str = ""
    state: str = "submitted"
    attempt: int = 0
    node: str = ""
    external_id: str | None = None
    submitted_by: str = ""
    last_progress_at: float = 0.0
    last_alive_at: float = 0.0

    Submitted = contract.JobSubmitted
    ExternalIdRecorded = contract.JobExternalIdRecorded
    Started = contract.JobStarted
    Alive = contract.JobAlive
    Progressed = contract.JobProgressed
    OutputProduced = contract.JobOutputProduced
    Completed = contract.JobCompleted
    Failed = contract.JobFailed
    Cancelled = contract.JobCancelled

    def access_object(self) -> str:
        return _entity_object(self.entity_id)

    @event(Submitted)
    def __init__(
        self,
        entity_id: str,
        farm: str,
        job_type: str,
        profile: str,
        lock_hash: str,
        entry: str | None,
        params: dict[str, Any],
        inputs_hash: str,
        title: str,
        submitted_by: str,
        caused_by: str = "",
    ) -> None:
        self.entity_id = entity_id
        self.submitted_by = submitted_by
        self.state = "submitted"
        self.attempt = 0
        self.node = ""
        self.external_id = None
        self.last_progress_at = 0.0
        self.last_alive_at = 0.0
        self.outputs: dict[str, dict[str, Any]] = {}  # this attempt's outputs: key -> data

    @event(ExternalIdRecorded)
    def _external(self, external_id: str) -> None:
        self.external_id = external_id

    @event(Started)
    def _started(self, attempt: int, node: str) -> None:
        self.attempt = attempt
        self.node = node
        self.state = "running"
        self.outputs = {}

    @event(OutputProduced)
    def _output(self, attempt: int, key: str, data: dict[str, Any]) -> None:
        self.outputs[key] = data

    @event(Alive)
    def _alive(self, attempt: int, at: float) -> None:
        self.last_alive_at = at

    @event(Progressed)
    def _progress(self, attempt: int, percent: float | None, message: str, at: float) -> None:
        self.last_progress_at = at

    @event(Completed)
    def _complete(self, attempt: int, exit_code: int, outputs_ref: str, outputs: dict[str, Any]) -> None:
        self.state = "completed"

    @event(Failed)
    def _fail(self, attempt: int, exit_code: int | None, reason: str, logs_ref: str) -> None:
        self.state = "failed"

    @event(Cancelled)
    def _cancel(self, reason: str) -> None:
        self.state = "cancelled"


module.aggregate(Job, read_permission="jobs:read")


# -- commands ---------------------------------------------------------------------


def _fence(job: Job, attempt: int, *, running: bool = True) -> None:
    """Refuse a farm command for a finished job or another attempt."""
    if job.state in FINISHED or (running and job.state == "failed"):
        raise CommandRejected(f"job {job.id} is {job.state}")
    if attempt < job.attempt:
        raise CommandRejected(f"stale attempt {attempt} (current {job.attempt})")
    if attempt > job.attempt:
        raise CommandRejected(f"attempt {attempt} was not started (current {job.attempt})")
    if running and job.state != "running":
        raise CommandRejected(f"job {job.id} is not running ({job.state})")


@module.command(contract.submit_job, aggregate=Job, permission="jobs:submit", on=submit_on)
def submit(ctx: CommandCtx, payload: SubmitJob) -> Job:
    """A job for an entity, in the environment of ``lock_hash``."""
    created = ctx.module.read_events(
        after=0, limit=1, filter=EventFilter.of(event_types=["entities.Entity.Created"], stream_ids=[payload.entity_id])
    )
    if not created:
        raise CommandRejected(f"no entity {payload.entity_id}")
    return Job(**payload.model_dump(), submitted_by=ctx.actor)


@module.command(contract.record_external_id, aggregate=Job, permission="jobs:run", on=job_on)
def record_external(ctx: CommandCtx, job: Job, payload: RecordExternalId) -> None:
    """The farm's own id for the job (Deadline's job id)."""
    if job.state in FINISHED:
        raise CommandRejected(f"job {job.id} is {job.state}")
    if job.external_id != payload.external_id:
        job._external(external_id=payload.external_id)


@module.command(contract.start_job, aggregate=Job, permission="jobs:run", on=job_on)
def start(ctx: CommandCtx, job: Job, payload: StartJob) -> None:
    """An attempt starts on a node; a later attempt fences the earlier ones out."""
    if job.state in FINISHED:
        raise CommandRejected(f"job {job.id} is {job.state}")
    if payload.attempt == job.attempt and job.state == "running" and payload.node == job.node:
        return  # the same start again
    if payload.attempt <= job.attempt:
        raise CommandRejected(f"stale attempt {payload.attempt} (current {job.attempt})")
    job._started(attempt=payload.attempt, node=payload.node)


@module.command(contract.heartbeat, aggregate=Job, permission="jobs:run", on=job_on)
def alive(ctx: CommandCtx, job: Job, payload: Heartbeat) -> None:
    _fence(job, payload.attempt)
    now = time.time()
    if now - max(job.last_alive_at, job.last_progress_at) >= ALIVE_EVERY:
        job._alive(attempt=payload.attempt, at=now)


@module.command(contract.progress_job, aggregate=Job, permission="jobs:run", on=job_on)
def progress(ctx: CommandCtx, job: Job, payload: ProgressJob) -> None:
    _fence(job, payload.attempt)
    now = time.time()
    if now - job.last_progress_at >= PROGRESS_EVERY:
        job._progress(attempt=payload.attempt, percent=payload.percent, message=payload.message, at=now)


@module.command(contract.record_output, aggregate=Job, permission="jobs:run", on=job_on)
def record_output(ctx: CommandCtx, job: Job, payload: RecordOutput) -> None:
    """An output of the running attempt, as it is produced (V3-D56); the same key with the
    same data again is a no-op, other data under a key already recorded is refused."""
    _fence(job, payload.attempt)
    if payload.key in job.outputs:
        if job.outputs[payload.key] == payload.data:
            return
        raise CommandRejected(f"output {payload.key!r} of attempt {payload.attempt} was already recorded")
    if len(job.outputs) >= MAX_OUTPUTS:
        raise CommandRejected(f"attempt {payload.attempt} recorded {MAX_OUTPUTS} outputs already (the limit)")
    job._output(attempt=payload.attempt, key=payload.key, data=payload.data)


@module.command(contract.complete_job, aggregate=Job, permission="jobs:run", on=job_on)
def complete(ctx: CommandCtx, job: Job, payload: CompleteJob) -> None:
    _fence(job, payload.attempt)
    job._complete(
        attempt=payload.attempt, exit_code=payload.exit_code, outputs_ref=payload.outputs_ref, outputs=payload.outputs
    )


@module.command(contract.fail_job, aggregate=Job, permission="jobs:run", on=job_on)
def fail(ctx: CommandCtx, job: Job, payload: FailJob) -> None:
    """An attempt failed (``attempt=0``: before any started, for example the
    environment could not be built on the node)."""
    _fence(job, payload.attempt, running=job.state != "submitted")
    job._fail(attempt=payload.attempt, exit_code=payload.exit_code, reason=payload.reason, logs_ref=payload.logs_ref)


@module.command(contract.cancel_job, aggregate=Job, permission="jobs:cancel", on=job_on)
def cancel(ctx: CommandCtx, job: Job, payload: CancelJob) -> None:
    if job.state in FINISHED:
        raise CommandRejected(f"job {job.id} is {job.state}")
    job._cancel(reason=payload.reason)


# -- projection -------------------------------------------------------------------

metadata = MetaData()
jobs_table = Table(
    "jobs_jobs",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("entity_id", String(36), nullable=False, index=True),
    Column("title", String, nullable=False),
    Column("farm", String(64), nullable=False, index=True),
    Column("job_type", String(128), nullable=False),
    Column("profile", String(128), nullable=False),
    Column("lock_hash", String(128), nullable=False),
    Column("entry", String, nullable=True),
    Column("inputs_hash", String(128), nullable=False),
    Column("submitted_by", String, nullable=False),
    Column("external_id", String, nullable=True),
    Column("state", String(16), nullable=False, index=True),
    Column("attempt", Integer, nullable=False),
    Column("node", String, nullable=True),
    Column("percent", Float, nullable=True),
    Column("message", Text, nullable=True),
    Column("exit_code", Integer, nullable=True),
    Column("reason", Text, nullable=True),
    Column("outputs_ref", String, nullable=True),
    Column("outputs", JSON, nullable=True),
    Column("caused_by", String, nullable=True, index=True),
    Column("logs_ref", String, nullable=True),
    Column("submitted_at", DateTime(timezone=True), nullable=True),
    Column("started_at", DateTime(timezone=True), nullable=True),
    Column("ended_at", DateTime(timezone=True), nullable=True),
    Column("last_seen_at", DateTime(timezone=True), nullable=True, index=True),
    Column("version", Integer, nullable=False),
)


class JobsProjection(Projection):
    name = "jobs.jobs"
    metadata = metadata
    event_types = frozenset(
        {
            "jobs.Job.Submitted",
            "jobs.Job.ExternalIdRecorded",
            "jobs.Job.Started",
            "jobs.Job.Alive",
            "jobs.Job.Progressed",
            "jobs.Job.Completed",
            "jobs.Job.Failed",
            "jobs.Job.Cancelled",
        }
    )

    def handle(self, conn: Any, ev: StoredEvent) -> None:
        t = jobs_table
        d = ev.data
        at: datetime = ev.occurred_at
        row = t.c.id == ev.aggregate_id
        v = ev.aggregate_version
        match ev.event_type:
            case "jobs.Job.Submitted":
                conn.execute(
                    insert(t).values(
                        id=ev.aggregate_id,
                        entity_id=d["entity_id"],
                        title=d.get("title") or "",
                        farm=d["farm"],
                        job_type=d["job_type"],
                        profile=d["profile"],
                        lock_hash=d["lock_hash"],
                        entry=d.get("entry"),
                        inputs_hash=d.get("inputs_hash") or "",
                        submitted_by=d["submitted_by"],
                        caused_by=d.get("caused_by") or None,
                        state="submitted",
                        attempt=0,
                        submitted_at=at,
                        last_seen_at=at,
                        version=v,
                    )
                )
            case "jobs.Job.ExternalIdRecorded":
                conn.execute(update(t).where(row).values(external_id=d["external_id"], version=v))
            case "jobs.Job.Started":
                conn.execute(
                    update(t)
                    .where(row)
                    .values(
                        state="running",
                        attempt=d["attempt"],
                        node=d["node"],
                        started_at=at,
                        last_seen_at=at,
                        percent=None,
                        message=None,
                        exit_code=None,
                        reason=None,
                        ended_at=None,
                        version=v,
                    )
                )
            case "jobs.Job.Alive":
                conn.execute(update(t).where(row).values(last_seen_at=at, version=v))
            case "jobs.Job.Progressed":
                conn.execute(
                    update(t)
                    .where(row)
                    .values(percent=d.get("percent"), message=d.get("message") or None, last_seen_at=at, version=v)
                )
            case "jobs.Job.Completed":
                conn.execute(
                    update(t)
                    .where(row)
                    .values(
                        state="completed",
                        exit_code=d.get("exit_code", 0),
                        outputs_ref=d.get("outputs_ref") or None,
                        outputs=d.get("outputs") or None,
                        ended_at=at,
                        percent=100.0,
                        version=v,
                    )
                )
            case "jobs.Job.Failed":
                conn.execute(
                    update(t)
                    .where(row)
                    .values(
                        state="failed",
                        exit_code=d.get("exit_code"),
                        reason=d["reason"],
                        logs_ref=d.get("logs_ref") or None,
                        ended_at=at,
                        version=v,
                    )
                )
            case "jobs.Job.Cancelled":
                conn.execute(
                    update(t)
                    .where(row)
                    .values(state="cancelled", reason=d.get("reason") or None, ended_at=at, version=v)
                )


module.projection(JobsProjection())


# -- queries ----------------------------------------------------------------------

_COLUMNS = [c for c in jobs_table.c if c.name != "version"]


def _row(r: Any) -> JobRow:
    return JobRow.model_validate(dict(r._mapping))


@module.query(contract.get_job, permission="jobs:read", projections=("jobs.jobs",))
def get_job(ctx: QueryCtx, params: GetJobParams) -> JobRow:
    t = jobs_table
    r = ctx.conn.execute(select(*_COLUMNS).where(t.c.id == params.id, ctx.visible(t.c.entity_id, "jobs:read"))).first()
    if r is None:
        raise CommandRejected(f"no job {params.id}")
    return _row(r)


@module.query(contract.list_jobs, permission="jobs:read", projections=("jobs.jobs",))
def list_jobs(ctx: QueryCtx, params: ListJobsParams) -> list[JobRow]:
    """The jobs the caller may read, newest first."""
    t = jobs_table
    q = select(*_COLUMNS).where(ctx.visible(t.c.entity_id, "jobs:read"))
    if params.entity_id:
        q = q.where(t.c.entity_id == params.entity_id)
    if params.state:
        q = q.where(t.c.state == params.state)
    if params.farm:
        q = q.where(t.c.farm == params.farm)
    q = q.order_by(t.c.submitted_at.desc(), t.c.id).limit(params.limit)
    return [_row(r) for r in ctx.conn.execute(q)]


@module.query(contract.lost_jobs, permission="jobs:run", projections=("jobs.jobs",))
def lost_jobs(ctx: QueryCtx, params: LostJobsParams) -> list[JobRow]:
    """Running jobs with no sign from their node (start, heartbeat, progress) for
    ``silent_for`` seconds: what the watchdog fails."""
    from datetime import UTC, timedelta

    t = jobs_table
    limit = datetime.now(UTC) - timedelta(seconds=params.silent_for)
    q = (
        select(*_COLUMNS)
        .where(t.c.state == "running", t.c.last_seen_at < limit, ctx.visible(t.c.entity_id, "jobs:run"))
        .order_by(t.c.last_seen_at)
    )
    return [_row(r) for r in ctx.conn.execute(q)]


@module.query(contract.job_token, permission="jobs:read")
def job_token(ctx: QueryCtx, params: JobTokenParams) -> JobToken:
    """A job token for the farm node (V3-D33): only the job's submitter gets one, while
    the job is not finished. It acts as the submitter, for the job's farm commands only."""
    found = ctx.module.read_events(
        after=0, limit=1, filter=EventFilter.of(event_types=["jobs.Job.Submitted"], stream_ids=[params.id])
    )
    if not found or found[0].data.get("submitted_by") != ctx.principal.actor:
        raise CommandRejected(f"no job {params.id} submitted by you")
    if not ctx.module.allows(ctx.principal, "jobs:submit", _entity_object(str(found[0].data["entity_id"]))):
        raise CommandRejected(f"no job {params.id} submitted by you")
    job = ctx.module.load(Job, params.id)
    if job.state in FINISHED:
        raise CommandRejected(f"job {params.id} is {job.state}")
    org = getattr(ctx.module, "_org", None)
    if org is None:
        raise CommandRejected("job tokens need the org")
    token, expires = org.job_tokens.issue(
        actor=ctx.principal.actor,
        job_id=params.id,
        commands=contract.FARM_COMMANDS,
        lock_hash=str(found[0].data["lock_hash"]),
    )
    return JobToken(token=token, expires_at=expires, job_id=params.id, commands=list(contract.FARM_COMMANDS))
