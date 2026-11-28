"""Sending a ``jobs`` job to Deadline (headless-and-farm.md, "Deadline adapter").

The submitter (a DCC plugin, an app, a script) first submits the job to the org
(``jobs.submit_job``), then calls :func:`submit`: the job becomes a Deadline
**CommandLine** job that runs, on a worker::

    tgzr run --org <org> --context <entity> --profile <profile> --lock <hash> \\
        [--background] [--entry <entry>] [--env TGZR_JOB_FRAMES=<STARTFRAME>-<ENDFRAME>] -- [<file>]

with ``TGZR_JOB_TOKEN`` (the job's token, V3-D33), ``TGZR_JOB_ID`` and
``TGZR_ORG`` in the job's environment: the worker's agent fetches the lock with
the token and builds the job's environment by its lock hash, and the TGZR event
plugin reports the job's life. Deadline's job id is recorded on the job.

Workers run an agent (``tgzr --headless``) on an unmanaged home whose package
indexes were approved (``tgzr managed-by none``, ``tgzr approve <index>``): a job
token runs no queries, so the publisher policy is the worker's own.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx
from tgzr.orgs.modules.jobs import contract as jobs

__all__ = ["DeadlineError", "DeadlineWebService", "job_documents", "submit"]


class DeadlineError(Exception):
    """The Deadline Web Service refused the job (or cannot be reached)."""


class DeadlineWebService:
    """The few calls tgzr makes to Deadline's Web Service (REST, ``/api/jobs``)."""

    def __init__(self, url: str, *, auth: tuple[str, str] | None = None, http: httpx.Client | None = None) -> None:
        self.url = url.rstrip("/")
        self.http = http or httpx.Client(timeout=30, auth=auth)

    def submit(self, job_info: Mapping[str, str], plugin_info: Mapping[str, str]) -> str:
        """Create the job; returns Deadline's job id."""
        body = {"JobInfo": dict(job_info), "PluginInfo": dict(plugin_info), "AuxFiles": [], "IdOnly": True}
        try:
            r = self.http.post(self.url + "/api/jobs", json=body)
        except httpx.TransportError as e:
            raise DeadlineError(f"the Deadline Web Service at {self.url} cannot be reached: {e}") from e
        if r.status_code >= 400:
            raise DeadlineError(f"Deadline refused the job: {r.status_code} {r.text.strip()[:300]}")
        data = r.json()
        job_id = data.get("_id") if isinstance(data, dict) else None
        if not job_id:
            raise DeadlineError(f"Deadline answered no job id: {str(data)[:300]}")
        return str(job_id)


def _quote(arg: str) -> str:
    return f'"{arg}"' if (not arg or any(c in arg for c in ' \t"')) else arg


def job_documents(
    row: jobs.JobRow,
    token: str,
    *,
    org: str,
    tgzr: str = "tgzr",
    file: str | None = None,
    frames: str | None = None,
    chunk_size: int = 1,
    priority: int = 50,
    pool: str | None = None,
    group: str | None = None,
    extra_env: Mapping[str, str] | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    """Deadline's ``JobInfo`` and ``PluginInfo`` for a submitted job (CommandLine plugin)."""
    args = ["run", "--org", org, "--context", row.entity_id, "--profile", row.profile, "--lock", row.lock_hash]
    if row.profile.startswith("dcc:"):
        args.append("--background")
    if row.entry:
        args += ["--entry", row.entry]
    if frames:
        args += ["--env", "TGZR_JOB_FRAMES=<STARTFRAME>-<ENDFRAME>"]
    args.append("--")
    if file:
        args.append(file)
    env = {
        "TGZR_ORG": org,
        "TGZR_JOB_ID": row.id,
        "TGZR_JOB_TOKEN": token,
        "TGZR_LOCK_HASH": row.lock_hash,
        **dict(extra_env or {}),
    }
    job_info = {
        "Name": row.title or f"{row.job_type} {row.id[:8]}",
        "Plugin": "CommandLine",
        "Frames": frames or "0",
        "ChunkSize": str(chunk_size),
        "Priority": str(priority),
        "ExtraInfoKeyValue0": f"tgzr_job={row.id}",
    }
    if pool:
        job_info["Pool"] = pool
    if group:
        job_info["Group"] = group
    for i, (key, value) in enumerate(env.items()):
        job_info[f"EnvironmentKeyValue{i}"] = f"{key}={value}"
    plugin_info = {"Executable": tgzr, "Arguments": " ".join(_quote(a) for a in args), "Shell": "default"}
    return job_info, plugin_info


def _params(session: Any, job_id: str) -> dict[str, Any]:
    """The job's ``params`` (from its ``Submitted`` event, which the submitter may read)."""
    for ev in session.events(stream_ids=[job_id], event_types=["jobs.Job.Submitted"], limit=1):
        return dict(ev.data.get("params") or {})
    return {}


def submit(session: Any, job_id: str, web_service: DeadlineWebService, *, org: str | None = None, **kw: Any) -> str:
    """Send the submitted job ``job_id`` to Deadline as its submitter (who alone gets
    its token); records Deadline's id on the job and returns it. ``file`` and
    ``frames`` default to the job's ``params``; other keywords go to :func:`job_documents`."""
    row: jobs.JobRow = session.query(jobs.get_job, jobs.GetJobParams(id=job_id))
    token = session.query(jobs.job_token, jobs.JobTokenParams(id=job_id)).token
    params = _params(session, job_id)
    kw.setdefault("file", params.get("file"))
    kw.setdefault("frames", params.get("frames"))
    job_info, plugin_info = job_documents(row, token, org=org or session.org_url, **kw)
    deadline_id = web_service.submit(job_info, plugin_info)
    session.command(
        jobs.record_external_id,
        jobs.RecordExternalId(external_id=deadline_id),
        aggregate_id=job_id,
        idempotency_key=f"{job_id}:deadline:external",
    )
    return deadline_id
