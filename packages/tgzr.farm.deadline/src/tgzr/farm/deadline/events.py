"""The TGZR Deadline event plugin's logic (headless-and-farm.md, "Deadline adapter").

Standard library only: Deadline runs it in its own Python, where tgzr is not
installed (``tgzr-deadline install-plugin`` copies this file next to the
plugin as ``tgzr_events.py``). A tgzr job is a Deadline job whose environment
holds ``TGZR_ORG``, ``TGZR_JOB_ID`` and ``TGZR_JOB_TOKEN`` (set by
:func:`tgzr.farm.deadline.submit.submit`); other jobs are ignored.

Each event becomes one ``jobs.Job`` command on ``POST <org>/commands``,
authenticated by the job's token (V3-D33), with an idempotency key
``<job id>:<attempt>:<what>``: Deadline retrying an event applies it once.
Attempts are counted in the job's extra info (``tgzr_attempt``): each start is
a new attempt, so a requeued job's old worker is fenced out by the org.
"""

from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any, Protocol

__all__ = ["ATTEMPT_KEY", "DeadlineJob", "TgzrJobEvents", "http_post"]

ORG_VAR, JOB_VAR, TOKEN_VAR = "TGZR_ORG", "TGZR_JOB_ID", "TGZR_JOB_TOKEN"
ATTEMPT_KEY = "tgzr_attempt"

Post = Callable[[str, dict[str, Any], dict[str, str]], tuple[int, Any]]


class DeadlineJob(Protocol):
    """What the logic needs of a Deadline job (the plugin adapts Deadline's ``Job``)."""

    job_id: str

    def env(self, key: str) -> str | None: ...

    def extra(self, key: str) -> str | None: ...

    def set_extra(self, key: str, value: str) -> None: ...


def http_post(url: str, body: dict[str, Any], headers: dict[str, str], timeout: float = 20) -> tuple[int, Any]:
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - the org's URL
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except ValueError:
            return e.code, None


class TgzrJobEvents:
    """Deadline events -> ``jobs.Job`` commands."""

    def __init__(self, post: Post = http_post, log: Callable[[str], None] = print, node: str | None = None) -> None:
        self.post = post
        self.log = log
        self.node = node or socket.gethostname()

    @staticmethod
    def attempt(job: DeadlineJob) -> int:
        try:
            return int(job.extra(ATTEMPT_KEY) or 0)
        except ValueError:
            return 0

    def _send(self, job: DeadlineJob, command: str, payload: dict[str, Any], key: str) -> bool:
        org, job_id, token = job.env(ORG_VAR), job.env(JOB_VAR), job.env(TOKEN_VAR)
        if not (org and job_id and token):
            return False  # not a tgzr job
        status, body = self.post(
            org.rstrip("/") + "/commands",
            {"command": f"jobs.Job.{command}", "aggregate_id": job_id, "payload": payload},
            {"Authorization": f"Bearer {token}", "Idempotency-Key": f"{job_id}:{key}"},
        )
        if status >= 400:
            detail = body.get("detail") if isinstance(body, dict) else body
            self.log(
                f"TGZR: jobs.Job.{command} refused for tgzr job {job_id} (Deadline {job.job_id}): {status} {detail}"
            )
            return False
        return True

    def on_submitted(self, job: DeadlineJob) -> bool:
        return self._send(job, "record_external_id", {"external_id": job.job_id}, "external")

    def on_started(self, job: DeadlineJob) -> bool:
        attempt = self.attempt(job) + 1
        job.set_extra(ATTEMPT_KEY, str(attempt))
        return self._send(job, "start", {"attempt": attempt, "node": self.node}, f"{attempt}:start")

    def on_finished(self, job: DeadlineJob) -> bool:
        attempt = self.attempt(job)
        return self._send(job, "complete", {"attempt": attempt, "exit_code": 0}, f"{attempt}:complete")

    def on_failed(self, job: DeadlineJob, reason: str = "the Deadline job failed") -> bool:
        attempt = self.attempt(job)
        return self._send(job, "fail", {"attempt": attempt, "reason": reason}, f"{attempt}:fail")

    def on_heartbeat(self, job: DeadlineJob) -> bool:
        """From house cleaning, for a running job: one per minute at most is kept by the org."""
        attempt = self.attempt(job)
        if attempt < 1:
            return False
        minute = int(time.time() // 60)
        return self._send(job, "heartbeat", {"attempt": attempt}, f"{attempt}:alive:{minute}")

    def on_progress(self, job: DeadlineJob, percent: float, message: str = "") -> bool:
        attempt = self.attempt(job)
        bucket = int(time.time() // 30)
        payload = {"attempt": attempt, "percent": max(0.0, min(100.0, percent)), "message": message}
        return self._send(job, "progress", payload, f"{attempt}:progress:{bucket}")
