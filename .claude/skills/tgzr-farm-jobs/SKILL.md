---
name: tgzr-farm-jobs
description: Farm jobs in tgzr - the farm-neutral jobs module (tgzr.orgs.modules.jobs - submit, start, progress, complete, fail, cancel, attempt fencing, throttled progress and heartbeats, the watchdog), org-signed job tokens that let a farm node act for the submitter on one job only, entry points as the job's work (tgzr run --entry, a job is an entry in a lock hash), and farm adapters (the Deadline event plugin). Use when submitting a render or batch job from a DCC plugin, a NiceApp or a script, writing a farm adapter or a node-side runner, following jobs in an app or a reactor, or debugging a job refused for a stale attempt, a finished job or a job token.
---

# Farm jobs in tgzr

A **job** is "an entry in a lock hash" (V3-D52): what to run (`job_type`, `entry`,
`params`), in which environment (`profile`, `lock_hash`) and for which entity. The org
records its life as events; the farm manager (Deadline...) schedules it; reactors and
apps only see the events. Packages:

- `tgzr.orgs.modules.jobs`: the contract (`contract.py`, imports without the org), the
  org side (`[org]`), the watchdog (`[watchdog]`).
- `tgzr.farm.deadline`: the Deadline adapter (submit helper, event plugin).

## Submitting

```python
from tgzr.orgs.modules.jobs import contract as jobs

result = session.command(
    jobs.submit_job,
    jobs.SubmitJob(
        entity_id=shot_id,
        farm="deadline",
        job_type="blender.render",
        profile="dcc:blender",  # the environment the node runs
        lock_hash=ctx.lock_hash,  # the exact environment: a re-run uses the same one
        entry="studio.render:run",  # run on the node (tgzr run --entry)
        params={"frames": "1-100"},  # no personal data: events cannot be erased
        title="SH010 render",
    ),
    idempotency_key=idempotency_key_for("render", shot_id, file, frames),
)
token = session.query(jobs.job_token, {"id": result.aggregate_id})  # for the farm node
```

- From a DCC plugin the lock hash is `ctx.lock_hash` (the node runs the artist's plugins);
  the reference is `tgzr.dcc.blender.example.submit_render` and its entry `render`.
- Permissions are checked on the job's entity: `jobs:submit` and `jobs:cancel` for
  contributors, `jobs:read` for viewers, `jobs:run` (the farm commands) for contributors,
  org admins and services with `org:self#reactor`.

## Job tokens (V3-D33)

`jobs.token` gives the **submitter only** a JWT signed by the org (`GET
/.well-known/jwks.json`): it acts as the submitter, for that job's farm commands
(`record_external_id`, `start`, `heartbeat`, `progress`, `record_output`, `complete`, `fail`), until the job
is finished. The org accepts it on `POST /commands` and `GET /locks/{hash}` only; it runs
no queries. Hand it to the farm (an environment variable of the farm job), never a
refresh token. Events from the node carry the submitter as actor and `app = job:<id>`.

## The node's side

1. `tgzr envs ensure --org <org> --lock <hash>` (a pre-task step): the job's environment.
2. `jobs.Job.start {attempt, node}`; then `progress {attempt, percent, message}` and
   `heartbeat {attempt}` while it runs; `record_output {attempt, key, data}` for each output
   as it is produced (V3-D56); then `complete {attempt, exit_code, outputs_ref, outputs}` or
   `fail {attempt, reason, logs_ref}`. Inside the job, `tgzr.orgs.connect.script.current.session`
   acts with the job's token (`TGZR_JOB_TOKEN`) and `current.job_id` names the job.
3. Send an idempotency key with each (`<job id>:<attempt>:<seq>`): farm retries apply once.

- **Attempt fencing:** a command of an older attempt is refused, `stale attempt 2 (current
  3)`. A failed job may start again with a higher attempt (the farm's retry); a completed
  or cancelled one may not.
- **Throttling:** one `Progressed` per job per 30 s and one `Alive` per minute are kept;
  the others are accepted and dropped (progress counts as a sign of life).
- **Large data stays out of events:** logs and outputs are references (a blob, a storage
  path), and messages hold no personal data.

## Deadline (`tgzr.farm.deadline`)

```python
from tgzr.farm.deadline.submit import DeadlineWebService, submit

deadline_id = submit(session, job_id, DeadlineWebService("http://deadline:8081"), pool="gpu")
```

- The job becomes a **CommandLine** job running `tgzr run --org ... --context ... --profile ...
  --lock <hash> [--background] [--entry ...] [--env TGZR_JOB_FRAMES=<STARTFRAME>-<ENDFRAME>] -- [file]`,
  with `TGZR_JOB_TOKEN`, `TGZR_JOB_ID` and `TGZR_ORG` in its environment. `file` and `frames`
  default to the job's `params`. Deadline's id is recorded (`external_id`).
- **The TGZR event plugin** (`tgzr-deadline install-plugin <repository>`, then enable it in
  Deadline Monitor) reports each start (a new attempt), heartbeats (house cleaning), completion
  and failure, with the job's token. Its logic, `tgzr.farm.deadline.events`, uses the standard
  library only (Deadline's Python).
- **Workers:** `tgzr --headless` on an unmanaged home with approved indexes (`tgzr managed-by
  none`, `tgzr approve <index>`); the agent fetches the job's lock with its token.

## The watchdog

`python -m tgzr.orgs.modules.jobs.watchdog --org URL --client-id ID --client-secret-file F`
(a service with `org:self#reactor`) fails running jobs with no sign for `--silent-for`
seconds (default 600), `reason="lost: ..."`. `jobs.lost` lists them. A node that comes back
is fenced out (`job ... is failed`).

## Following jobs

`jobs.list {entity_id?, state?, farm?}` and `jobs.get {id}` (the caller's readable jobs);
in a NiceApp, `@app.on_org_events("jobs.Job")` to redraw on changes.

## Pipelines: orchestrators chain jobs (V3-D56)

A pipeline (export meshes, build a USD stage, render it) is one job per step, each in its
own environment. An **orchestrator** is a reactor following `jobs.Job` events and submitting
the next jobs:

- The stream: `Submitted` (`submitted_by`, `caused_by`), `ExternalIdRecorded`, `Started` (each
  attempt and its node: e.g. tell the owner's team), `Progressed`/`Alive`, `OutputProduced`
  (`{attempt, key, data}`, as the job goes: fan out per output), then `Completed` (`outputs`),
  `Failed` or `Cancelled`.
- Submit the next job with `caused_by=<job id>` and an idempotency key from what triggered
  it: `after:<job id>:<output key>` (a retried attempt re-emits the same keys), the event id
  otherwise. Reactors receive events at least once: the key makes a redelivery a no-op.
- `data` and `outputs` are small JSON (16 KiB per output, 64 KiB per job): references to
  storage, not the data. The same key with other data in one attempt is refused.
- Outputs of an attempt that later fails stay facts; decide per job type.

**The next job's environment (V3-D57):** an orchestrator has no DCC, so it asks the org for
a farm lock: `session.query(environments.context, {"entity_id": e, "profile": "dcc:blender",
"dcc_version": "5.3.0", "farm": True})` (optionally `target` to choose the platform). The org
resolves it with the Blender 5.3.0 an enrolled host reported (its Python target and bundled
packages); submit with the answer's `lock_hash`. Hosts report their DCCs when they enroll
(`tgzr reactors enroll`), when their supervisor starts, and with `tgzr reactors report-dccs`;
`org.host_dccs` lists the catalog. A host finds its DCCs with the org root's `launchers`
environment (V3-D60: `POST /hosts/me/launchers` gives its lock, the agent builds it and runs
the launcher probe); a job running on the node chooses its DCC install from that catalog
(the job token runs no queries), so run `report-dccs` again after installing a DCC. A DCC's bundled packages resolve even when the index lacks
their versions (placeholder wheels): a requirement the bundled version does not meet fails
with uv's reason.

## Testing

The module's tests (`packages/tgzr.orgs.modules.jobs/tests`) show every rule against an
in-process org (`org_conftest` fixtures): fencing, throttling, idempotent retries, the
watchdog with a fake session, job tokens in process and through the HTTP API.
