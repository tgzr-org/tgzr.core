# tgzr.orgs.modules.jobs

A first-party org module: **farm-neutral jobs** (headless-and-farm.md, V3-D27).

A job is "an entry in a lock hash" (V3-D52): what to run (`job_type`, `entry`, `params`), in which
environment (`profile`, `lock_hash`) and for which entity. Farm adapters (`tgzr.farm.deadline`...)
report its life; reactors, NiceApps and dashboards only see its events.

- **Events** (`jobs.Job`): `Submitted`, `ExternalIdRecorded`, `Started` (attempt, node), `Alive`
  (heartbeat, at most one a minute), `Progressed` (at most one per 30 s), `Completed`, `Failed`,
  `Cancelled`. Logs and outputs are references (`logs_ref`, `outputs_ref`), never content.
- **Attempt fencing:** a command of an older attempt is refused (`stale attempt 2 (current 3)`); a
  failed job may start again with a higher attempt (a farm retry).
- **Job tokens** (V3-D33): `jobs.token` gives the submitter a token for the job's farm commands
  (signed by the org; `GET /.well-known/jwks.json`). It acts as the submitter, for that job only,
  until the job is finished.
- **Watchdog:** `python -m tgzr.orgs.modules.jobs.watchdog` (extra `watchdog`) fails running jobs
  whose node went silent, with `reason="lost"`.
- **Permissions:** `jobs:read` (entity viewer), `jobs:submit` and `jobs:cancel` (entity
  contributor, org admin), `jobs:run` (entity contributor, org admin, or `org:self#reactor` for farm
  services and the watchdog).

```python
from tgzr.orgs.modules.jobs import contract as jobs

job = session.command(
    jobs.submit_job,
    jobs.SubmitJob(
        entity_id=shot_id,
        farm="deadline",
        job_type="blender.render",
        profile="dcc:blender",
        lock_hash=lock_hash,
        entry="tgzr.dcc.blender.example:render",
        params={"frames": "1-100"},
    ),
)
token = session.query(jobs.job_token, {"id": job.aggregate_id}).token  # give it to the farm node
```

The base install is the contract; the org installs `tgzr.orgs.modules.jobs[org]`.
