"""The jobs watchdog (headless-and-farm.md "Jobs module"): fails running jobs
whose farm node went silent, with ``reason="lost"``.

A reactor shipped with the module: run it next to the org (``tgzr.orgs.org
reactors``) or on the farm, with the client credentials of a service that has
``org:self#reactor`` (``jobs:run`` and ``jobs:read`` on every entity)::

    python -m tgzr.orgs.modules.jobs.watchdog --org https://org.example \\
        --client-id ... --client-secret-file secrets/watchdog [--silent-for 600] [--every 60]

Needs ``tgzr.orgs.modules.jobs[watchdog]`` (``tgzr.orgs.connect``). A node that
comes back after it was declared lost is fenced out: its commands are refused
(``job ... is failed``), and a farm retry starts a new attempt.
"""

from __future__ import annotations

import argparse
import logging
import time
from pathlib import Path
from typing import Any

from . import contract

__all__ = ["check_once", "main"]

log = logging.getLogger("tgzr.orgs.modules.jobs.watchdog")


def check_once(session: Any, *, silent_for: float = 600.0) -> list[str]:
    """Fail every running job silent for ``silent_for`` seconds; returns their ids.
    Each command carries an idempotency key, so a retried round fails a job once."""
    from tgzr.orgs.connect import idempotency_key_for

    lost: list[str] = []
    for job in session.query(contract.lost_jobs, contract.LostJobsParams(silent_for=silent_for)):
        reason = f"lost: no sign from {job.node or 'the farm node'} for {int(silent_for)} s"
        try:
            session.command(
                contract.fail_job,
                contract.FailJob(attempt=job.attempt, reason=reason),
                aggregate_id=job.id,
                idempotency_key=idempotency_key_for("jobs.watchdog", job.id, str(job.attempt)),
            )
        except Exception as e:  # noqa: BLE001 - the job moved meanwhile (completed, restarted): next round
            log.info("job %s not failed: %s", job.id, e)
            continue
        log.warning("job %s failed: %s", job.id, reason)
        lost.append(job.id)
    return lost


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="python -m tgzr.orgs.modules.jobs.watchdog", description=(__doc__ or "").split("\n\n")[0]
    )
    p.add_argument("--org", required=True, help="the org's URL")
    p.add_argument("--client-id", required=True, help="the watchdog service's client id")
    p.add_argument("--client-secret-file", required=True, type=Path, help="a file holding its client secret")
    p.add_argument("--silent-for", type=float, default=600.0, help="seconds without a sign before a job is lost")
    p.add_argument("--every", type=float, default=60.0, help="seconds between two rounds")
    p.add_argument("--once", action="store_true", help="one round, then exit")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from tgzr.orgs.connect import ClientCredentials, OrgSession

    secret = args.client_secret_file.read_text(encoding="utf-8").strip()
    with OrgSession(args.org, ClientCredentials.for_org(args.org, args.client_id, secret)) as session:
        while True:
            try:
                check_once(session, silent_for=args.silent_for)
            except Exception as e:  # noqa: BLE001 - an org restart: try again next round
                log.error("watchdog round failed: %s", e)
            if args.once:
                return 0
            time.sleep(args.every)


if __name__ == "__main__":
    raise SystemExit(main())
