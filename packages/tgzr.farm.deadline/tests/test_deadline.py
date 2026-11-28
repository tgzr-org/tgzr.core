"""The Deadline adapter (V3-D27): the submit helper against a fake Web Service, the event
plugin's logic against the org's API with the job's token (V3-D33), the plugin installer."""

from __future__ import annotations

import json
import py_compile

import httpx
import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.jobs.server
import tgzr.orgs.modules.tasks.server
from fastapi.testclient import TestClient
from org_conftest import *  # noqa: F403 - the org fixtures
from org_conftest import ISSUER, member_token
from tgzr.farm.deadline.cli import install_plugin
from tgzr.farm.deadline.events import TgzrJobEvents
from tgzr.farm.deadline.submit import DeadlineWebService, job_documents, submit
from tgzr.orgs.org.api.app import create_app
from tgzr.orgs.org.auth import system_principal

A = system_principal("test")
LOCK = "c3" + "1" * 62
ORG = "https://org.test"


@pytest.fixture
def first_party_modules():
    return [
        tgzr.orgs.modules.directory.server.module,
        tgzr.orgs.modules.tasks.server.module,
        tgzr.orgs.modules.jobs.server.module,
    ]


class Session:
    """The submitter's OrgSession, in process (the calls tgzr.farm.deadline makes)."""

    org_url = ORG

    def __init__(self, org, principal) -> None:
        self.org, self.p = org, principal

    def query(self, ref, params):
        self.org.catch_up()
        ns, name = ref.name.split(".", 1)
        return self.org.queries.run(self.p, ns, name, params.model_dump() if hasattr(params, "model_dump") else params)

    def command(self, ref, payload, *, aggregate_id=None, idempotency_key=None):
        stream, name = ref.name.rsplit(".", 1)
        data = payload.model_dump() if hasattr(payload, "model_dump") else payload
        return self.org.commands.execute(self.p, stream, name, data, aggregate_id, idempotency_key=idempotency_key)

    def events(self, *, stream_ids=None, event_types=None, limit=100, **_):
        found = self.org.store.read(after=0, limit=10_000)
        return [e for e in found if e.stream_id in (stream_ids or [e.stream_id]) and e.event_type in event_types][
            :limit
        ]


@pytest.fixture
def farm(org, issuer):
    org.seed_access()
    org.seed_entity_types()
    px = org.commands.execute(A, "entities.Entity", "create", {"type": "project", "code": "PX"}).aggregate_id
    ben = org.authenticator.authenticate(member_token(org, issuer, "ben", "member"))
    org.commands.execute(
        A,
        "access.Tuple",
        "grant",
        {"object": f"entity:{px}", "relation": "contributor", "subject": f"user:{ISSUER}|ben"},
    )
    org.catch_up()
    session = Session(org, ben)
    job = org.commands.execute(
        ben,
        "jobs.Job",
        "submit",
        {
            "entity_id": px,
            "farm": "deadline",
            "job_type": "blender.render",
            "profile": "dcc:blender",
            "lock_hash": LOCK,
            "entry": "tgzr.dcc.blender.example:render",
            "params": {"file": "/shots/sh010 v2.blend", "frames": "1-10"},
            "title": "SH010 render",
        },
    ).aggregate_id
    return session, job, px


class FakeWebService:
    def __init__(self) -> None:
        self.bodies: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/jobs"
        self.bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"_id": f"dl-{len(self.bodies)}"})


class FakeDeadlineJob:
    """A Deadline job made from the JobInfo tgzr submitted."""

    def __init__(self, job_id: str, job_info: dict) -> None:
        self.job_id = job_id
        self._env = dict(v.split("=", 1) for k, v in job_info.items() if k.startswith("EnvironmentKeyValue"))
        self._extra: dict[str, str] = {}

    def env(self, key):
        return self._env.get(key)

    def extra(self, key):
        return self._extra.get(key)

    def set_extra(self, key, value):
        self._extra[key] = value


def test_job_documents_run_the_job_in_its_lock_hash_with_its_token(farm):
    session, job, px = farm
    row = session.query(tgzr.orgs.modules.jobs.contract.get_job, {"id": job})
    info, plugin = job_documents(row, "tok", org=ORG, file="/shots/sh010 v2.blend", frames="1-10", pool="gpu")
    assert info["Plugin"] == "CommandLine" and info["Frames"] == "1-10" and info["Pool"] == "gpu"
    assert info["Name"] == "SH010 render" and info["ExtraInfoKeyValue0"] == f"tgzr_job={job}"
    env = dict(v.split("=", 1) for k, v in info.items() if k.startswith("EnvironmentKeyValue"))
    assert env == {"TGZR_ORG": ORG, "TGZR_JOB_ID": job, "TGZR_JOB_TOKEN": "tok", "TGZR_LOCK_HASH": LOCK}
    assert plugin["Executable"] == "tgzr"
    assert plugin["Arguments"] == (
        f"run --org {ORG} --context {px} --profile dcc:blender --lock {LOCK} --background"
        " --entry tgzr.dcc.blender.example:render --env TGZR_JOB_FRAMES=<STARTFRAME>-<ENDFRAME>"
        ' -- "/shots/sh010 v2.blend"'
    )


def test_submit_and_the_event_plugin_report_the_jobs_life_with_its_token(farm, org):
    session, job, _ = farm
    fake = FakeWebService()
    ws = DeadlineWebService("http://deadline.test:8081", http=httpx.Client(transport=httpx.MockTransport(fake.handler)))
    assert submit(session, job, ws) == "dl-1"
    job_info = fake.bodies[0]["JobInfo"]
    assert job_info["Frames"] == "1-10"  # from the job's params
    get = tgzr.orgs.modules.jobs.contract.get_job
    assert session.query(get, {"id": job}).external_id == "dl-1"

    with TestClient(create_app(org)) as http:

        def post(url, body, headers):
            r = http.post(url.removeprefix(ORG), json=body, headers=headers)
            return r.status_code, r.json()

        events = TgzrJobEvents(post=post, node="worker-7", log=lambda m: None)
        dl = FakeDeadlineJob("dl-1", job_info)
        assert events.on_submitted(dl)  # the same id again: nothing new
        assert events.on_started(dl) and dl.extra("tgzr_attempt") == "1"
        assert events.on_heartbeat(dl)
        assert events.on_failed(dl)  # the first attempt failed...
        assert events.on_started(dl)  # ... Deadline requeued it: attempt 2
        row = session.query(get, {"id": job})
        assert (row.state, row.attempt, row.node) == ("running", 2, "worker-7")
        assert events.on_finished(dl)
        assert session.query(get, {"id": job}).state == "completed"
        assert not events.on_heartbeat(dl)  # finished: refused, and logged
        started = [e for e in org.store.read(after=0, limit=1000) if e.event_type == "jobs.Job.Started"]
        assert started[-1].app == f"job:{job}" and started[-1].actor == f"{ISSUER}|ben"


def test_jobs_without_tgzr_variables_are_ignored():
    posted = []
    events = TgzrJobEvents(post=lambda *a: posted.append(a) or (200, {}))
    assert not events.on_started(FakeDeadlineJob("dl-9", {"EnvironmentKeyValue0": "OTHER=1"}))
    assert posted == []


def test_install_plugin_copies_the_plugin_and_its_logic(tmp_path):
    with pytest.raises(FileNotFoundError, match="not a Deadline repository"):
        install_plugin(tmp_path)
    (tmp_path / "custom").mkdir()
    folder = install_plugin(tmp_path)
    assert sorted(p.name for p in folder.iterdir()) == ["TGZR.param", "TGZR.py", "tgzr_events.py"]
    for name in ("TGZR.py", "tgzr_events.py"):
        py_compile.compile(str(folder / name), doraise=True)
