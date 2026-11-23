"""The example rules and the reactor loop, against a fake org (rx_fakes, from
the sdk's tests) with a fake tasks module. The end-to-end test against a real
org is packages/tgzr.orgs.org/tests/test_reactor_e2e.py."""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

import pytest
from rx_fakes import ACTOR, ORG, FakeOrg, make_event
from tgzr.orgs.contract import ProblemCode, ProblemError
from tgzr.orgs.reactors.example.cli import load_reactor, notes
from tgzr.orgs.reactors.example.config import Settings
from tgzr.orgs.reactors.sdk import Fatal
from tgzr.orgs.reactors.sdk.cli import check, load_settings

PERSON = "11111111-1111-1111-1111-111111111111"
TRIAGE = "22222222-2222-2222-2222-222222222222"
PROJECT = "33333333-3333-3333-3333-333333333333"


class FakeTasks:
    """The entities builtin's create, the tasks.Assignment commands and the board query, on a FakeOrg."""

    def __init__(self, org: FakeOrg) -> None:
        self.people: set[str] = set()
        self.projects: set[str] = {PROJECT}
        self.tasks: dict[str, dict[str, Any]] = {}
        org.commands["entities.Entity.create"] = self.create
        org.commands["tasks.Assignment.assign"] = self.assign
        org.queries["tasks.board"] = self.board

    def add(self, code: str, assignee_id: str | None = None, done: bool = False, name: str = "") -> str:
        tid = str(uuid.uuid4())
        self.tasks[tid] = {
            "id": tid,
            "code": code,
            "name": name or code,
            "parent_id": PROJECT,
            "done": done,
            "assignee_id": assignee_id,
            "assignee_name": None,
        }
        return tid

    def create(self, envelope: dict[str, Any]) -> str:
        payload = envelope["payload"]
        assert payload["type"] == "task"
        if payload["parent_id"] not in self.projects:
            raise ProblemError.of(ProblemCode.NOT_FOUND, f"no entity {payload['parent_id']}")
        return self.add(payload["code"], name=payload["name"])

    def assign(self, envelope: dict[str, Any]) -> str:
        tid = envelope["aggregate_id"]
        if envelope["payload"]["person_id"] not in self.people:
            raise ProblemError.of(ProblemCode.REJECTED, f"unknown person {envelope['payload']['person_id']}")
        self.tasks[tid]["assignee_id"] = envelope["payload"]["person_id"]
        return tid

    def board(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        who = params.get("assignee_id")
        return [t for t in self.tasks.values() if not who or t["assignee_id"] == who]


@pytest.fixture
def org() -> FakeOrg:
    return FakeOrg()


@pytest.fixture
def tasks(org) -> FakeTasks:
    return FakeTasks(org)


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        org_url=ORG,
        onboarding_project=PROJECT,
        state_file=tmp_path / "state.json",
        dead_letter_file=tmp_path / "dead.json",
        backoff_start=0.001,
        backoff_max=0.002,
    )


@pytest.fixture
def reactor():
    return load_reactor()


@pytest.fixture
def runner(org, settings, reactor):
    with org.session() as session:
        yield reactor.runner(settings, session)


def registered(position=1, person=PERSON, name="Ada", event_id=None):
    return make_event(
        position, "directory.Person.Registered", person, {"name": name, "email": "ada@x.io"}, event_id=event_id
    )


def created(tasks: FakeTasks, task_id: str, actor="https://issuer.test|bob", type_="task"):
    t = tasks.tasks[task_id]
    data = {"type": type_, "code": t["code"], "name": t["name"], "parent_id": t["parent_id"]}
    return make_event(5, "entities.Entity.Created", task_id, data, actor=actor)


# -- 1. onboarding --------------------------------------------------------------------


def test_onboarding_creates_an_assigned_task(tasks, runner):
    tasks.people.add(PERSON)
    assert runner.handle(registered())
    (task,) = tasks.tasks.values()
    assert task["name"] == "Onboard Ada" and task["assignee_id"] == PERSON and task["parent_id"] == PROJECT


def test_a_duplicated_event_creates_the_task_once(org, tasks, runner, caplog):
    tasks.people.add(PERSON)
    with caplog.at_level(logging.INFO, logger="tgzr.orgs.reactors.example"):
        runner.handle(registered())
        runner.handle(registered())  # e.g. redelivered after a reconnect or a crash before the checkpoint
    assert len(tasks.tasks) == 1
    assert org.applied_names() == ["entities.Entity.create", "tasks.Assignment.assign"]
    # two commands per run, the same two keys on the replay
    assert len(org.received_keys) == 4 and org.received_keys[:2] == org.received_keys[2:]
    assert len(set(org.received_keys)) == 2
    assert "was already created" in caplog.text


def test_another_registration_is_another_task(org, tasks, runner):
    tasks.people.add(PERSON)
    runner.handle(registered(1, event_id="E1"))
    runner.handle(registered(9, event_id="E2", name="Ada"))  # a new event: a new key
    assert len(tasks.tasks) == 2


def test_onboarding_waits_for_the_projection(org, tasks, runner):
    tasks.people.add(PERSON)
    org.fail["/queries"] = [503] * 5  # more than the session's own retries: the reactor retries
    assert runner.handle(registered())
    assert len(tasks.tasks) == 1


def test_onboarding_rejected_is_skipped(tasks, runner, caplog):
    # The tasks module does not know this person (e.g. archived): skip, don't block.
    with caplog.at_level(logging.INFO):
        assert runner.handle(registered())
    (task,) = tasks.tasks.values()  # created, but the assignment was refused
    assert task["assignee_id"] is None and "refused" in caplog.text
    assert len(runner.dead_letters) == 0


def test_onboarding_under_an_unknown_project_is_skipped(tasks, runner, caplog):
    tasks.people.add(PERSON)
    runner.settings.onboarding_project = "44444444-4444-4444-4444-444444444444"
    with caplog.at_level(logging.INFO):
        assert runner.handle(registered())
    assert not tasks.tasks and "refused" in caplog.text
    assert len(runner.dead_letters) == 0


def test_the_project_setting_is_required(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # no .env here
    monkeypatch.setenv("TGZR_REACTOR_ORG_URL", ORG)
    monkeypatch.delenv("TGZR_REACTOR_ONBOARDING_PROJECT", raising=False)
    with pytest.raises(SystemExit, match="TGZR_REACTOR_ONBOARDING_PROJECT"):
        load_settings(Settings)


def test_erased_name(tasks, runner):
    tasks.people.add(PERSON)
    runner.handle(registered(name=None))
    assert [t["name"] for t in tasks.tasks.values()] == ["Onboard new person"]


# -- 2. triage ------------------------------------------------------------------------------


def test_triage_ignores_other_entity_types(org, tasks, runner):
    runner.settings.triage_assignee_id = TRIAGE
    tasks.people.add(TRIAGE)
    tid = tasks.add("p")
    runner.handle(created(tasks, tid, type_="project"))
    assert tasks.tasks[tid]["assignee_id"] is None and not org.received_keys


def test_triage_off_without_assignee(org, tasks, runner):
    tid = tasks.add("t")
    runner.handle(created(tasks, tid))
    assert tasks.tasks[tid]["assignee_id"] is None and not org.received_keys


def test_triage_assigns_unassigned_tasks(tasks, runner):
    runner.settings.triage_assignee_id = TRIAGE
    tasks.people.add(TRIAGE)
    tid = tasks.add("t")
    runner.handle(created(tasks, tid))
    assert tasks.tasks[tid]["assignee_id"] == TRIAGE


def test_triage_leaves_assigned_done_and_own_tasks(org, tasks, runner):
    runner.settings.triage_assignee_id = TRIAGE
    tasks.people.add(TRIAGE)
    assigned = tasks.add("a", assignee_id=PERSON)  # assigned right after it was created
    done = tasks.add("d", done=True)
    own = tasks.add("o")
    for ev in (created(tasks, assigned), created(tasks, done), created(tasks, own, actor=ACTOR)):
        runner.handle(ev)
    assert tasks.tasks[assigned]["assignee_id"] == PERSON
    assert tasks.tasks[done]["assignee_id"] is None and tasks.tasks[own]["assignee_id"] is None
    assert not org.received_keys


def test_triage_with_an_unknown_person_is_skipped(tasks, runner, caplog):
    runner.settings.triage_assignee_id = TRIAGE  # not in the directory
    tid = tasks.add("t")
    assert runner.handle(created(tasks, tid))
    assert "cannot assign" in caplog.text


# -- 3. completion log -----------------------------------------------------------------


def test_completion_is_logged_only(org, runner, caplog):
    with caplog.at_level(logging.INFO, logger="tgzr.orgs.reactors.example"):
        runner.handle(make_event(9, "tasks.Assignment.Completed", "t-1", actor="https://issuer.test|bob"))
    assert "task t-1 completed by https://issuer.test|bob" in caplog.text and not org.received_keys


# -- the loop ---------------------------------------------------------------------------


def test_run_checkpoints_resumes_and_replays_once(org, tasks, settings, reactor):
    tasks.people.add(PERSON)
    org.stream_head = 2
    org.add(registered(3))
    org.add(make_event(4, "tasks.Assignment.Completed", "t-1"))

    def run() -> None:
        org.idle.clear()
        with org.session() as session:
            reactor.run(settings, session=session, stop=org.idle, reconnect_delay=0.01)

    run()
    assert json.loads(settings.state_file.read_text()) == {"org": ORG, "position": 4}
    assert org.stream_requests[0]["last_event_id"] is None  # first run: from the head
    run()
    assert org.stream_requests[-1]["last_event_id"] == "4"  # resumed: nothing handled twice
    settings.state_file.write_text(json.dumps({"org": ORG, "position": 0}))  # a replay
    run()
    assert len(tasks.tasks) == 1
    assert org.applied_names() == ["entities.Entity.create", "tasks.Assignment.assign"]


def test_forbidden_command_is_fatal(org, tasks, runner):
    tasks.people.add(PERSON)
    org.fail["/commands"] = [403]
    with pytest.raises(Fatal, match="refused the reactor"):
        runner.handle(registered())


def test_check(org, settings, reactor, capsys):
    org.event_types = ["directory.Person.Registered", "entities.Entity.Created", "tasks.Assignment.Completed"]
    with org.session() as session:
        assert check(reactor, settings, session=session, notes=notes)
        assert "TRIAGE_ASSIGNEE_ID is not set" in capsys.readouterr().out
        org.permissions = ["tasks:read"]
        assert not check(reactor, settings, session=session, notes=notes)
    out = capsys.readouterr().out
    assert "MISSING  directory:read" in out and "MISSING  tasks:write" in out and "not ready" in out
    assert "MISSING  entities:write" in out and "MISSING  entities:read" in out
