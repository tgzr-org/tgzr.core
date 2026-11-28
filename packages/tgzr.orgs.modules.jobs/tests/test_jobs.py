"""The jobs module (V3-D27): events, attempt fencing, throttling, idempotent farm retries,
the watchdog, and org-signed job tokens (V3-D33)."""

from __future__ import annotations

import time

import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.jobs.server
import tgzr.orgs.modules.tasks.server
from fastapi.testclient import TestClient
from org_conftest import *  # noqa: F403 - the org fixtures (org, issuer...)
from org_conftest import ISSUER, member_token
from tgzr.orgs.modules.jobs import contract as jobs
from tgzr.orgs.org.api.app import create_app
from tgzr.orgs.org.auth import AuthError, Forbidden, system_principal
from tgzr.orgs.org.modules import CommandRejected

A = system_principal("test")
LOCK = "c3" + "1" * 62


@pytest.fixture
def first_party_modules():
    return [
        tgzr.orgs.modules.directory.server.module,
        tgzr.orgs.modules.tasks.server.module,
        tgzr.orgs.modules.jobs.server.module,
    ]


class Studio:
    """A project PX; ben is a contributor on it, cy only a viewer."""

    def __init__(self, org, issuer) -> None:
        self.org = org
        org.seed_access()
        org.seed_entity_types()
        self.px = org.commands.execute(A, "entities.Entity", "create", {"type": "project", "code": "PX"}).aggregate_id
        self.ben = org.authenticator.authenticate(member_token(org, issuer, "ben", "member"))
        self.cy = org.authenticator.authenticate(member_token(org, issuer, "cy", "member"))
        for sub, relation in (("ben", "contributor"), ("cy", "viewer")):
            org.commands.execute(
                A,
                "access.Tuple",
                "grant",
                {"object": f"entity:{self.px}", "relation": relation, "subject": f"user:{ISSUER}|{sub}"},
            )
        org.catch_up()

    def submit(self, who=None, **kw) -> str:
        payload = {"entity_id": self.px, "job_type": "blender.render", "profile": "dcc:blender", "lock_hash": LOCK}
        payload.update(kw)
        res = self.org.commands.execute(who or self.ben, "jobs.Job", "submit", payload)
        return res.aggregate_id

    def do(self, who, command: str, job_id: str, payload: dict | None = None, **kw):
        return self.org.commands.execute(who, "jobs.Job", command, payload or {}, job_id, **kw)

    def row(self, job_id: str) -> jobs.JobRow:
        self.org.catch_up()
        return self.org.queries.run(self.ben, "jobs", "get", {"id": job_id})


@pytest.fixture
def studio(org, issuer):
    return Studio(org, issuer)


def test_a_job_records_its_environment_and_its_life(studio):
    job = studio.submit(entry="studio.render:run", params={"frames": "1-10"}, inputs_hash="abc", farm="deadline")
    row = studio.row(job)
    assert (row.state, row.lock_hash, row.entry, row.inputs_hash, row.farm) == (
        "submitted",
        LOCK,
        "studio.render:run",
        "abc",
        "deadline",
    )
    assert row.submitted_by == f"{ISSUER}|ben"
    studio.do(studio.ben, "record_external_id", job, {"external_id": "dl-42"})
    studio.do(studio.ben, "start", job, {"attempt": 1, "node": "node-a"})
    studio.do(studio.ben, "progress", job, {"attempt": 1, "percent": 50, "message": "half"})
    studio.do(studio.ben, "complete", job, {"attempt": 1, "outputs_ref": "blob:sha256/x"})
    row = studio.row(job)
    assert (row.state, row.external_id, row.node, row.percent, row.outputs_ref) == (
        "completed",
        "dl-42",
        "node-a",
        100.0,
        "blob:sha256/x",
    )
    types = [e.event_type for e in studio.org.store.read(after=0, limit=1000) if e.stream_id == job]
    assert types == [
        "jobs.Job.Submitted",
        "jobs.Job.ExternalIdRecorded",
        "jobs.Job.Started",
        "jobs.Job.Progressed",
        "jobs.Job.Completed",
    ]
    with pytest.raises(CommandRejected, match="is completed"):
        studio.do(studio.ben, "start", job, {"attempt": 2})


def test_attempt_fencing_refuses_an_older_attempt(studio):
    job = studio.submit()
    studio.do(studio.ben, "start", job, {"attempt": 1, "node": "a"})
    studio.do(studio.ben, "fail", job, {"attempt": 1, "reason": "node crashed"})
    studio.do(studio.ben, "start", job, {"attempt": 2, "node": "b"})  # the farm retries
    with pytest.raises(CommandRejected, match=r"stale attempt 1 \(current 2\)"):
        studio.do(studio.ben, "progress", job, {"attempt": 1, "percent": 10})
    with pytest.raises(CommandRejected, match=r"stale attempt 1 \(current 2\)"):
        studio.do(studio.ben, "start", job, {"attempt": 1, "node": "a"})
    with pytest.raises(CommandRejected, match="attempt 3 was not started"):
        studio.do(studio.ben, "complete", job, {"attempt": 3})
    studio.do(studio.ben, "complete", job, {"attempt": 2})
    assert studio.row(job).state == "completed" and studio.row(job).attempt == 2


def test_progress_and_heartbeats_are_throttled(studio):
    job = studio.submit()
    studio.do(studio.ben, "start", job, {"attempt": 1})
    for pct in (10, 20, 30):
        studio.do(studio.ben, "progress", job, {"attempt": 1, "percent": pct})
    for _ in range(3):
        studio.do(studio.ben, "heartbeat", job, {"attempt": 1})
    types = [e.event_type for e in studio.org.store.read(after=0, limit=1000) if e.stream_id == job]
    assert types.count("jobs.Job.Progressed") == 1 and "jobs.Job.Alive" not in types  # progress counts as alive
    assert studio.row(job).percent == 10


def test_farm_retries_with_idempotency_keys_apply_once(studio):
    job = studio.submit()
    studio.do(studio.ben, "start", job, {"attempt": 1}, idempotency_key=f"{job}:1:0")
    again = studio.do(studio.ben, "start", job, {"attempt": 1}, idempotency_key=f"{job}:1:0")
    assert again.replayed
    studio.do(studio.ben, "complete", job, {"attempt": 1}, idempotency_key=f"{job}:1:1")
    assert studio.do(studio.ben, "complete", job, {"attempt": 1}, idempotency_key=f"{job}:1:1").replayed


def test_permissions_follow_the_jobs_entity(studio):
    with pytest.raises(Forbidden):
        studio.submit(who=studio.cy)  # a viewer may not submit
    job = studio.submit()
    studio.org.catch_up()
    assert [r.id for r in studio.org.queries.run(studio.cy, "jobs", "list", {})] == [job]  # but reads
    with pytest.raises(Forbidden):
        studio.do(studio.cy, "start", job, {"attempt": 1})
    with pytest.raises(Forbidden):  # checked first: a refusal does not tell whether the entity exists
        studio.submit(entity_id="nope")
    with pytest.raises(CommandRejected, match="no entity"):
        studio.submit(who=A, entity_id="nope")


def test_the_watchdog_fails_silent_jobs(studio):
    from tgzr.orgs.modules.jobs.watchdog import check_once

    quiet, done = studio.submit(), studio.submit()
    studio.do(studio.ben, "start", quiet, {"attempt": 1, "node": "node-a"})
    studio.do(studio.ben, "start", done, {"attempt": 1})
    studio.do(studio.ben, "complete", done, {"attempt": 1})
    studio.org.catch_up()
    time.sleep(0.2)

    class Session:  # the watchdog's OrgSession, in process with a farm service's rights
        def query(self, ref, params):
            return studio.org.queries.run(A, "jobs", ref.name.split(".", 1)[1], params)

        def command(self, ref, payload, *, aggregate_id, idempotency_key):
            stream, name = ref.name.rsplit(".", 1)
            return studio.org.commands.execute(A, stream, name, payload, aggregate_id, idempotency_key=idempotency_key)

    assert check_once(Session(), silent_for=0.1) == [quiet]
    row = studio.row(quiet)
    assert row.state == "failed" and row.reason.startswith("lost: no sign from node-a")
    assert check_once(Session(), silent_for=0.1) == []
    with pytest.raises(CommandRejected, match="is failed"):  # the node came back: fenced out
        studio.do(studio.ben, "progress", quiet, {"attempt": 1, "percent": 90})


# -- job tokens (V3-D33) ------------------------------------------------------------------------


def _token(studio, job: str, who=None) -> str:
    return studio.org.queries.run(who or studio.ben, "jobs", "token", {"id": job}).token


def test_a_job_token_acts_as_the_submitter_for_its_job_only(studio):
    job, other = studio.submit(), studio.submit()
    token = _token(studio, job)
    p = studio.org.authenticator.authenticate(token, allow_job=True)
    assert (p.actor, p.job_id, p.app) == (studio.ben.actor, job, f"job:{job}")
    studio.do(p, "start", job, {"attempt": 1, "node": "farm-1"})
    with pytest.raises(Forbidden, match="a job token"):
        studio.do(p, "start", other, {"attempt": 1})
    with pytest.raises(Forbidden, match="a job token"):
        studio.do(p, "cancel", job)  # not a farm command
    with pytest.raises(Forbidden, match="runs no queries"):
        studio.org.queries.run(p, "jobs", "list", {})
    studio.do(p, "complete", job, {"attempt": 1})
    with pytest.raises(CommandRejected, match="is completed"):  # valid only while the job runs
        studio.do(p, "progress", job, {"attempt": 1})
    started = [e for e in studio.org.store.read(after=0, limit=1000) if e.event_type == "jobs.Job.Started"]
    assert started[-1].actor == studio.ben.actor and started[-1].app == f"job:{job}"


def test_job_tokens_are_given_to_the_submitter_and_refused_elsewhere(studio, issuer):
    job = studio.submit()
    with pytest.raises(CommandRejected, match="submitted by you"):
        _token(studio, job, studio.cy)
    token = _token(studio, job)
    with pytest.raises(AuthError, match="only for its job's commands"):
        studio.org.authenticator.authenticate(token)  # admin UI, CLI...: never
    forged = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    with pytest.raises(AuthError):
        studio.org.authenticator.authenticate(forged, allow_job=True)
    studio.do(studio.ben, "cancel", job, {"reason": "changed my mind"})
    with pytest.raises(CommandRejected, match="is cancelled"):
        _token(studio, job)


def test_the_api_takes_a_job_token_for_commands_and_locks_only(studio, org):
    job = studio.submit()
    token = _token(studio, job)
    with TestClient(create_app(org)) as http:
        auth = {"Authorization": f"Bearer {token}"}
        keys = http.get("/.well-known/jwks.json").json()["keys"]
        assert keys[0]["alg"] == "EdDSA" and keys[0]["kid"] == org.job_tokens.kid
        ok = http.post(
            "/commands",
            headers=auth,
            json={"command": "jobs.Job.start", "aggregate_id": job, "payload": {"attempt": 1}},
        )
        assert ok.status_code == 200, ok.text
        assert http.get("/events", headers=auth).status_code == 403
        assert http.post("/queries", headers=auth, json={"query": "jobs.list", "params": {}}).status_code == 403
        assert http.get("/me", headers=auth).status_code == 403


def test_a_job_token_dies_with_its_submitters_membership(studio, org):
    from tgzr.orgs.org.auth import NotAMember

    job = studio.submit()
    token = _token(studio, job)
    member = org.member_book.by_identity(ISSUER, "ben")
    org.commands.execute(A, "org.Member", "remove", {}, member.id)
    org.catch_up()
    org.member_book.refresh()
    with pytest.raises(NotAMember, match="not a member of this org any more"):
        org.authenticator.authenticate(token, allow_job=True)
