"""Background tasks of modules (module API 3.2): run while the org is up, restarted when they fail."""

from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient
from tgzr.orgs.contract.events import DomainEvent
from tgzr.orgs.contract.refs import CommandRef
from tgzr.orgs.org import background
from tgzr.orgs.org.api.app import create_app
from tgzr.orgs.org.modules import (
    BackgroundCtx,
    CommandCtx,
    Module,
    ModuleDefinitionError,
    NoPayload,
    OrgAggregate,
    OrgStopped,
    event,
)
from tgzr.orgs.org.modules.context import BackgroundGate, OwnershipError
from xorg_helpers import wait_until


class Heard(DomainEvent):
    TOPIC = "ear.Ear.Heard"


class Ear(OrgAggregate):
    TOPIC = "ear.Ear"

    @event(Heard)
    def __init__(self) -> None: ...


hear = CommandRef[NoPayload]("ear.Ear.hear", creates=True)


class Task:
    """What the module's task does, chosen by each test."""

    def __init__(self) -> None:
        self.runs = 0
        self.stopped = threading.Event()
        self.do = lambda ctx: None

    def __call__(self, ctx: BackgroundCtx) -> None:
        self.runs += 1
        self.do(ctx)
        ctx.stopping.wait(20)
        self.stopped.set()


@pytest.fixture
def task():
    return Task()


@pytest.fixture
def first_party_modules(task):
    module = Module(
        namespace="ear",
        version="1.0.0",
        publisher="platform",
        org_api=">=3.2,<4",
        permissions={"ear:hear": {"org": "admin"}},
    )
    module.aggregate(Ear, read_permission="ear:hear")

    @module.command(hear, aggregate=Ear, permission="ear:hear")
    def hear_(ctx: CommandCtx, payload: NoPayload) -> Ear:
        return Ear()

    module.background(name="listen")(task)
    return [module]


def heard(org) -> list:
    return [e for e in org.store.read(after=0, limit=1000) if e.event_type == "ear.Ear.Heard"]


def state(org) -> dict:
    return org.health()["background"]["ear.listen"]


def test_a_task_runs_from_start_to_stop_and_commands_its_module(org, task):
    results = []

    def do(ctx):
        results.extend(ctx.command(hear, idempotency_key="change-1") for _ in range(2))

    task.do = do
    org.catch_up()
    assert task.runs == 0 and state(org)["status"] == "stopped"  # not before the org starts
    org.start()
    wait_until(lambda: len(results) == 2, what="the commands")
    assert state(org) == {"status": "running", "attempts": 0, "last_error": None}
    org.stop()
    assert task.stopped.is_set() and state(org)["status"] == "stopped"
    (ev,) = heard(org)  # the same key: once
    assert results[1].replayed and results[1].aggregate_id == ev.stream_id
    assert ev.actor == "org|background:ear.listen"


def test_a_task_may_not_command_another_module(org, task):
    refused = []

    def do(ctx):
        try:
            ctx.command(CommandRef[NoPayload]("entities.Entity.create", creates=True), {"type": "folder", "code": "x"})
        except OwnershipError as e:
            refused.append(e)

    task.do = do
    org.start()
    wait_until(lambda: refused, what="the refusal")


def test_a_failing_task_starts_again_and_health_says_so(org, task, monkeypatch):
    org.background.backoff_base = 0.2

    def do(ctx):
        if task.runs < 3:
            raise ConnectionError("https://user:password@tracker.example")

    task.do = do
    org.start()
    wait_until(lambda: state(org)["status"] == "retrying", what="the failure")
    health = org.health()
    assert health["status"] == "degraded" and "ConnectionError" in health["errors"]["background:ear.listen"]
    assert "password" not in str(health)
    wait_until(lambda: task.runs == 3 and state(org)["status"] == "running", what="the third start")
    assert state(org)["attempts"] == 2  # it may fail again at once
    monkeypatch.setattr(background, "SETTLED", 0.0)
    assert state(org) == {"status": "running", "attempts": 0, "last_error": None}
    assert "background:ear.listen" not in org.health()["errors"]


def test_a_task_that_exits_has_failed(org, task):
    org.background.backoff_base = 30

    def do(ctx):
        raise SystemExit(1)

    task.do = do
    org.start()
    wait_until(lambda: state(org)["status"] == "retrying", what="the failure")
    health = org.health()
    assert health["status"] == "degraded" and "SystemExit" in health["errors"]["background:ear.listen"]


def test_the_log_says_what_failed_and_where_but_no_message(org, task, caplog):
    org.background.backoff_base = 30

    def do(ctx):
        try:
            raise ConnectionError("https://user:password@tracker.example")
        except ConnectionError as e:
            raise ValueError("cannot reach https://user:password@tracker.example") from e

    task.do = do
    org.start()
    wait_until(lambda: "ear.listen failed" in caplog.text, what="the log")
    assert "ValueError" in caplog.text and "caused by ConnectionError" in caplog.text
    assert "test_background.py" in caplog.text  # where it was raised
    assert "password@" not in caplog.text.replace('raise ConnectionError("https://user:password@', "").replace(
        'raise ValueError("cannot reach https://user:password@', ""
    )  # the lines of code are shown, the messages are not


def test_a_task_that_outlives_the_org_can_no_longer_use_it(org, task, monkeypatch):
    monkeypatch.setattr(background, "STOP_TIMEOUT", 0.1)
    release, refused = threading.Event(), []

    def do(ctx):
        module = ctx.module
        release.wait(20)
        for use in (lambda: ctx.command(hear), lambda: ctx.module, lambda: ctx.config, lambda: ctx.load(Ear, "x")):
            try:
                use()
            except OrgStopped:
                refused.append(module.namespace)

    task.do = do
    org.start()
    wait_until(lambda: task.runs, what="the start")
    org.stop()
    release.set()
    wait_until(lambda: len(refused) == 4, what="the refusals")
    assert heard(org) == []


def test_closing_waits_for_the_command_that_runs_and_refuses_the_next():
    gate, inside, release = BackgroundGate(), threading.Event(), threading.Event()

    def command():
        with gate:
            inside.set()
            release.wait(10)

    thread = threading.Thread(target=command, daemon=True)
    thread.start()
    assert inside.wait(10)
    assert gate.close(0.05) is False  # still running
    with pytest.raises(OrgStopped), gate:
        pass
    release.set()
    assert gate.close(10) is True
    thread.join(10)


def test_a_task_waiting_to_start_again_stops_at_once(org, task):
    org.background.backoff_base = 30

    def do(ctx):
        raise ValueError

    task.do = do
    org.start()
    wait_until(lambda: state(org)["status"] == "retrying", what="the failure")
    thread = org.background._tasks["ear.listen"].thread
    org.stop()
    assert not thread.is_alive() and task.runs == 1


def test_a_task_that_returns_is_finished_until_the_next_start(org, first_party_modules):
    runs = []
    spec = first_party_modules[0].background_tasks["listen"]
    object.__setattr__(spec, "handler", lambda ctx: runs.append(1))
    org.start()
    wait_until(lambda: state(org)["status"] == "finished", what="the end")
    assert org.health()["status"] == "ok"
    org.stop()
    org.start()
    wait_until(lambda: len(runs) == 2, what="the second start")


def test_a_task_that_does_not_stop_does_not_hold_the_org(org, task, monkeypatch, caplog):
    monkeypatch.setattr(background, "STOP_TIMEOUT", 0.1)
    release = threading.Event()
    task.do = lambda ctx: release.wait(20)
    org.start()
    wait_until(lambda: task.runs, what="the start")
    org.stop()
    assert "ear.listen did not stop" in caplog.text
    release.set()


def test_the_api_describes_tasks_and_health(org, task, issuer):
    with TestClient(create_app(org)) as client:
        wait_until(lambda: task.runs, what="the start")
        assert client.get("/health").json()["background"]["ear.listen"]["status"] == "running"
        auth = {"Authorization": f"Bearer {issuer.token()}"}
        assert client.get("/modules/ear", headers=auth).json()["background_tasks"] == ["listen"]
    assert task.stopped.is_set()


def test_two_tasks_of_one_name_are_refused(first_party_modules):
    with pytest.raises(ModuleDefinitionError):
        first_party_modules[0].background(name="listen")(lambda ctx: None)
