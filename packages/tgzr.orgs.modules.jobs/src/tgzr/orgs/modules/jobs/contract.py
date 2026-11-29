"""The jobs module's contract (V3-D10, V3-D27): events, models and typed handles.

A job is "an entry in a lock hash" (V3-D52): what to run (``job_type``,
``entry``, ``params``), in which environment (``profile``, ``lock_hash``) and
for which entity. Farm adapters (Deadline...) report its life with the farm
commands, fenced by attempt. Imports only pydantic and ``tgzr.orgs.contract``::

    from tgzr.orgs.modules.jobs import contract as jobs

    job = session.command(jobs.submit_job, jobs.SubmitJob(
        entity_id=shot, farm="deadline", job_type="blender.render", profile="dcc:blender",
        lock_hash=ctx.lock_hash, entry="studio.render:run", params={"frames": "1-100"},
    ))
    token = session.query(jobs.job_token, {"id": job.aggregate_id})  # for the farm node

Large data stays out of events: logs and output lists are references
(``logs_ref``, ``outputs_ref``: a blob or studio storage path). ``params`` and
messages must not hold personal data: events cannot be erased.

Pipelines (V3-D56) are jobs chained by orchestrators (reactors) following these
events: a running job reports each output as it is produced (``record_output``:
``jobs.Job.OutputProduced``, small JSON ``data`` under a ``key``), and what the
whole job produced on ``Completed`` (``outputs``). An orchestrator submits the
next job with ``caused_by`` and an idempotency key derived from what triggered it::

    session.command(jobs.submit_job, jobs.SubmitJob(..., caused_by=job_id),
                    idempotency_key=f"after:{job_id}:{output_key}")
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator
from tgzr.orgs.contract import CommandRef, DomainEvent, QueryRef

__all__ = [
    "FARM_COMMANDS",
    "FINISHED",
    "CancelJob",
    "CompleteJob",
    "FailJob",
    "GetJobParams",
    "Heartbeat",
    "JobAlive",
    "JobCancelled",
    "JobCompleted",
    "JobExternalIdRecorded",
    "JobFailed",
    "JobOutputProduced",
    "JobProgressed",
    "JobRow",
    "JobStarted",
    "JobState",
    "JobSubmitted",
    "JobToken",
    "JobTokenParams",
    "ListJobsParams",
    "LostJobsParams",
    "ProgressJob",
    "RecordExternalId",
    "RecordOutput",
    "StartJob",
    "SubmitJob",
    "cancel_job",
    "complete_job",
    "create_job",
    "fail_job",
    "get_job",
    "heartbeat",
    "job_token",
    "list_jobs",
    "lost_jobs",
    "progress_job",
    "record_external_id",
    "record_output",
    "start_job",
    "submit_job",
]

JobState = Literal["submitted", "running", "completed", "failed", "cancelled"]
FINISHED: frozenset[str] = frozenset({"completed", "cancelled"})  # a failed job may start again (a farm retry)
OUTPUT_DATA_BYTES = 16_384  # one output's data, as JSON: references, not the data itself
OUTPUTS_BYTES = 65_536  # a whole job's outputs on Completed, as JSON


def _small_json(value: dict[str, Any], limit: int, what: str) -> dict[str, Any]:
    size = len(json.dumps(value, separators=(",", ":"), default=str).encode())
    if size > limit:
        raise ValueError(f"{what} is {size} bytes as JSON (at most {limit}): store the data, reference it here")
    return value


# -- events (stream: jobs.Job, id = the job id) ------------------------------------------------


class JobSubmitted(DomainEvent):
    TOPIC = "jobs.Job.Submitted"
    entity_id: str
    farm: str
    job_type: str
    profile: str
    lock_hash: str
    entry: str | None = None
    params: dict[str, Any] = Field(default_factory=dict[str, Any])
    inputs_hash: str = ""
    title: str = ""
    submitted_by: str
    caused_by: str = Field(default="", description="What led to this job: a job id or an event id (V3-D56)")


class JobExternalIdRecorded(DomainEvent):
    TOPIC = "jobs.Job.ExternalIdRecorded"
    external_id: str


class JobStarted(DomainEvent):
    TOPIC = "jobs.Job.Started"
    attempt: int
    node: str


class JobAlive(DomainEvent):
    """A heartbeat, at most one per job per minute (``at``: the org's time, epoch seconds)."""

    TOPIC = "jobs.Job.Alive"
    attempt: int
    at: float


class JobProgressed(DomainEvent):
    """At most one per job per 30 seconds (``at``: the org's time, epoch seconds)."""

    TOPIC = "jobs.Job.Progressed"
    attempt: int
    percent: float | None = None
    message: str = ""
    at: float


class JobOutputProduced(DomainEvent):
    """An output of a running attempt, as it is produced (V3-D56): orchestrators start the
    next jobs from it without waiting for the whole job."""

    TOPIC = "jobs.Job.OutputProduced"
    attempt: int
    key: str
    data: dict[str, Any] = Field(default_factory=dict[str, Any])


class JobCompleted(DomainEvent):
    TOPIC = "jobs.Job.Completed"
    attempt: int
    exit_code: int = 0
    outputs_ref: str = ""
    # A plain default (pydantic copies it): the schema then says the property is optional.
    outputs: dict[str, Any] = Field(default={}, description="What the job produced, small JSON (V3-D56)")


class JobFailed(DomainEvent):
    TOPIC = "jobs.Job.Failed"
    attempt: int
    exit_code: int | None = None
    reason: str
    logs_ref: str = ""


class JobCancelled(DomainEvent):
    TOPIC = "jobs.Job.Cancelled"
    reason: str = ""


# -- commands ------------------------------------------------------------------------------


class SubmitJob(BaseModel):
    entity_id: str
    farm: str = Field(default="local", description="The farm adapter: deadline, local...")
    job_type: str = Field(description="What the job does: blender.render, symphony.publish...")
    profile: str = Field(description="The environment profile: dcc:blender, farm:render, python")
    lock_hash: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$")
    entry: str | None = Field(default=None, description="package.module:function run on the node (V3-D52)")
    params: dict[str, Any] = Field(default_factory=dict[str, Any])
    inputs_hash: str = ""
    title: str = ""
    caused_by: str = Field(
        default="", max_length=200, description="What led to this job: a job id or an event id (V3-D56)"
    )


class RecordExternalId(BaseModel):
    external_id: str = Field(min_length=1)


class StartJob(BaseModel):
    attempt: int = Field(ge=1)
    node: str = ""


class Heartbeat(BaseModel):
    attempt: int = Field(ge=0)


class ProgressJob(BaseModel):
    attempt: int = Field(ge=1)
    percent: float | None = Field(default=None, ge=0, le=100)
    message: str = Field(default="", max_length=500)


class RecordOutput(BaseModel):
    """One output of the running attempt (V3-D56). The same key with the same data again
    is a no-op; ``data`` holds references (paths, ranges), not the data itself."""

    attempt: int = Field(ge=1)
    key: str = Field(min_length=1, max_length=200, description="Names the output, e.g. 'SH010/mesh_lod0'")
    data: dict[str, Any] = Field(default_factory=dict[str, Any])

    @field_validator("data")
    @classmethod
    def _small(cls, v: dict[str, Any]) -> dict[str, Any]:
        return _small_json(v, OUTPUT_DATA_BYTES, "an output's data")


class CompleteJob(BaseModel):
    attempt: int = Field(ge=1)
    exit_code: int = 0
    outputs_ref: str = ""
    outputs: dict[str, Any] = Field(default_factory=dict[str, Any], description="What the job produced (V3-D56)")

    @field_validator("outputs")
    @classmethod
    def _small(cls, v: dict[str, Any]) -> dict[str, Any]:
        return _small_json(v, OUTPUTS_BYTES, "the outputs")


class FailJob(BaseModel):
    attempt: int = Field(ge=0, description="0: failed before any attempt started")
    exit_code: int | None = None
    reason: str = Field(min_length=1, max_length=500)
    logs_ref: str = ""


class CancelJob(BaseModel):
    reason: str = ""


submit_job = CommandRef[SubmitJob]("jobs.Job.submit", creates=True)
create_job = submit_job  # the name the M6 example plugin used
record_external_id = CommandRef[RecordExternalId]("jobs.Job.record_external_id")
start_job = CommandRef[StartJob]("jobs.Job.start")
heartbeat = CommandRef[Heartbeat]("jobs.Job.heartbeat")
progress_job = CommandRef[ProgressJob]("jobs.Job.progress")
record_output = CommandRef[RecordOutput]("jobs.Job.record_output")
complete_job = CommandRef[CompleteJob]("jobs.Job.complete")
fail_job = CommandRef[FailJob]("jobs.Job.fail")
cancel_job = CommandRef[CancelJob]("jobs.Job.cancel")

# The commands a job token allows, for its own job only (identity.md "Farm jobs").
FARM_COMMANDS: tuple[str, ...] = (
    record_external_id.name,
    start_job.name,
    heartbeat.name,
    progress_job.name,
    record_output.name,
    complete_job.name,
    fail_job.name,
)

# -- queries -------------------------------------------------------------------------------


class JobRow(BaseModel):
    id: str
    entity_id: str
    title: str
    farm: str
    job_type: str
    profile: str
    lock_hash: str
    entry: str | None
    inputs_hash: str
    submitted_by: str
    external_id: str | None
    state: JobState
    attempt: int
    node: str | None
    percent: float | None
    message: str | None
    exit_code: int | None
    reason: str | None
    outputs_ref: str | None
    outputs: dict[str, Any] | None = None  # on Completed (V3-D56)
    caused_by: str | None = None
    logs_ref: str | None
    submitted_at: datetime | None
    started_at: datetime | None
    ended_at: datetime | None
    last_seen_at: datetime | None


class GetJobParams(BaseModel):
    id: str


class ListJobsParams(BaseModel):
    entity_id: str | None = Field(default=None, description="Only the jobs of this entity")
    state: JobState | None = None
    farm: str | None = None
    limit: int = Field(default=100, ge=1, le=1000)


class LostJobsParams(BaseModel):
    silent_for: float = Field(default=600, gt=0, description="Seconds without a sign from the node")


class JobTokenParams(BaseModel):
    id: str


class JobToken(BaseModel):
    """A job token (identity.md "Farm jobs"): acts as the submitter, for this job's
    farm commands only, while the job is not finished."""

    token: str
    expires_at: datetime
    job_id: str
    commands: list[str]


get_job = QueryRef[GetJobParams, JobRow]("jobs.get")
list_jobs = QueryRef[ListJobsParams, list[JobRow]]("jobs.list")
lost_jobs = QueryRef[LostJobsParams, list[JobRow]]("jobs.lost")
job_token = QueryRef[JobTokenParams, JobToken]("jobs.token")
