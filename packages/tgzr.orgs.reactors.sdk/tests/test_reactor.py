"""The SDK against a fake org (rx_fakes): settings, checkpoint, automatic
idempotency keys, retries, dead letters, the SSE loop and trace continuation."""

from __future__ import annotations

import json
import logging
import threading

import pytest
from rx_fakes import ACTOR, ORG, FakeOrg, make_event
from tgzr.orgs.connect import idempotency_key_for
from tgzr.orgs.contract import ProblemCode, ProblemError
from tgzr.orgs.reactors.sdk import (
    Checkpoint,
    CheckpointMismatch,
    Context,
    DeadLetters,
    Fatal,
    MissingCredentials,
    Reactor,
    ReactorSettings,
    Skip,
    grants,
)
from tgzr.orgs.reactors.sdk.cli import check, dead_letters_drop, dead_letters_list, dead_letters_retry


class Settings(ReactorSettings):
    greeting: str = "hello"


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        org_url=ORG,
        state_file=tmp_path / "state.json",
        dead_letter_file=tmp_path / "dead.json",
        backoff_start=0.001,
        backoff_max=0.002,
        max_attempts=3,
    )


@pytest.fixture
def org() -> FakeOrg:
    fake = FakeOrg()
    created: dict[str, str] = {}

    def create(envelope: dict) -> str:
        created[envelope["payload"]["code"]] = aid = f"t-{len(created) + 1}"
        return aid

    fake.commands["entities.Entity.create"] = create
    fake.commands["tasks.Assignment.complete"] = lambda env: env["aggregate_id"]
    return fake


@pytest.fixture
def reactor() -> Reactor[Settings]:
    r: Reactor[Settings] = Reactor("acme.reactor")

    @r.on("a.B.Created", needs=["a:read", "entities:write"])
    def make_task(ctx: Context[Settings], event) -> None:
        ctx.command("entities.Entity.create", {"type": "task", "code": f"{ctx.settings.greeting}_{event.stream_id}"})

    return r


def run(reactor, settings, org: FakeOrg) -> None:
    """One run until the fake org has nothing new to send."""
    org.idle.clear()
    with org.session() as session:
        reactor.run(settings, session=session, stop=org.idle, reconnect_delay=0.01)


# -- settings and credentials ----------------------------------------------------------


def test_settings_from_the_environment(monkeypatch):
    monkeypatch.setenv("TGZR_REACTOR_ORG_URL", ORG)
    monkeypatch.setenv("TGZR_REACTOR_CLIENT_ID", "cid")
    monkeypatch.setenv("TGZR_REACTOR_CLIENT_SECRET", "s3cret")
    monkeypatch.setenv("TGZR_REACTOR_TOKEN_URL", "https://issuer.test/token")
    monkeypatch.setenv("TGZR_REACTOR_GREETING", "hi")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert (s.org_url, s.client_id, s.greeting, s.start) == (ORG, "cid", "hi", "head")
    assert "s3cret" not in repr(s)
    tokens = s.token_source()  # token_url given: no request to the org
    assert "s3cret" not in repr(tokens) and "issuer.test/token" in repr(tokens)


def test_missing_credentials_are_refused_clearly(settings, monkeypatch):
    monkeypatch.delenv("TGZR_REACTOR_API_TOKEN", raising=False)
    with pytest.raises(MissingCredentials, match="set TGZR_REACTOR_CLIENT_ID and TGZR_REACTOR_CLIENT_SECRET") as e:
        settings.token_source()
    assert "services create" in str(e.value)
    settings.client_id = "cid"
    with pytest.raises(MissingCredentials, match="set TGZR_REACTOR_CLIENT_SECRET \\("):
        settings.token_source()


def test_old_api_token_is_refused(settings, monkeypatch):
    monkeypatch.setenv("TGZR_REACTOR_API_TOKEN", "tgzr_x")
    with pytest.raises(MissingCredentials, match="org API tokens were removed"):
        settings.token_source()


def test_run_without_credentials_is_fatal(reactor, settings, monkeypatch):
    monkeypatch.delenv("TGZR_REACTOR_API_TOKEN", raising=False)
    with pytest.raises(Fatal, match="no client credentials"):
        reactor.run(settings)


# -- checkpoint --------------------------------------------------------------------------


def test_checkpoint_saves_atomically_and_never_backwards(tmp_path):
    path = tmp_path / "state.json"
    cp = Checkpoint(path, ORG + "/")
    assert cp.position is None
    cp.save(5)
    cp.save(3)
    assert json.loads(path.read_text()) == {"org": ORG, "position": 5}
    assert Checkpoint(path, ORG).position == 5
    assert not (tmp_path / "state.json.tmp").exists()


def test_checkpoint_of_another_org_is_refused(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"org": "https://other.test", "position": 2}))
    with pytest.raises(CheckpointMismatch, match="not on https://org.test"):
        Checkpoint(path, ORG)
    path.write_text(json.dumps({"position": 2}))
    with pytest.raises(CheckpointMismatch, match="does not say which org"):
        Checkpoint(path, ORG)


def test_run_checkpoints_and_resumes(reactor, settings, org):
    org.stream_head = 2
    org.add(make_event(3, "a.B.Created", "x"))
    run(reactor, settings, org)
    assert json.loads(settings.state_file.read_text()) == {"org": ORG, "position": 3}
    assert org.stream_requests[0] == {"last_event_id": None, "after": None}  # first run: the head
    assert org.applied_names() == ["entities.Entity.create"]

    org.add(make_event(4, "a.B.Created", "y"))
    run(reactor, settings, org)
    resumed = [r for r in org.stream_requests[1:] if r["last_event_id"] == "3"]
    assert resumed, org.stream_requests  # resumed after the saved position
    assert [c["payload"]["code"] for c in org.applied] == ["hello_x", "hello_y"]
    assert json.loads(settings.state_file.read_text())["position"] == 4


def test_the_head_is_saved_even_without_events(reactor, settings, org):
    org.head = 7
    run(reactor, settings, org)
    assert json.loads(settings.state_file.read_text()) == {"org": ORG, "position": 7}


def test_first_run_from_the_beginning(reactor, settings, org):
    settings.start = "beginning"
    org.head = 7
    run(reactor, settings, org)
    assert org.stream_requests[0]["after"] == "0"


def test_a_state_file_of_another_org_is_fatal(reactor, settings, org):
    settings.state_file.write_text(json.dumps({"org": "https://other.test", "position": 22}))
    with pytest.raises(Fatal, match="not on https://org.test"):
        run(reactor, settings, org)
    assert not org.stream_requests


# -- automatic idempotency keys ----------------------------------------------------------


def test_keys_are_derived_from_reactor_rule_event_and_call_index(reactor, settings, org):
    r: Reactor[Settings] = Reactor("acme.two")

    @r.on("a.B.Created")
    def two_calls(ctx: Context[Settings], event) -> None:
        ctx.command("entities.Entity.create", {"type": "task", "code": "one"})
        ctx.command("tasks.Assignment.complete", {}, aggregate_id="t-1")

    with org.session() as session:
        r.runner(settings, session).handle(make_event(1, "a.B.Created", event_id="E1"))
    assert org.received_keys == [
        idempotency_key_for("acme.two", "two_calls", "E1", 0),
        idempotency_key_for("acme.two", "two_calls", "E1", 1),
    ]


def test_a_duplicated_event_applies_once(reactor, settings, org, caplog):
    """The same event delivered twice (after a reconnect, a crash before the
    checkpoint, a replay): the org receives the same key and replays."""
    event = make_event(3, "a.B.Created", "x")
    results = []

    @reactor.on("a.B.Created", name="spy")
    def spy(ctx: Context[Settings], ev) -> None:
        results.append(ctx.command("tasks.Assignment.complete", {}, aggregate_id="t-9").replayed)

    with org.session() as session:
        runner = reactor.runner(settings, session)
        assert runner.handle(event) and runner.handle(event)
    assert org.received_keys[0] == org.received_keys[2] and org.received_keys[1] == org.received_keys[3]
    assert org.applied_names() == ["entities.Entity.create", "tasks.Assignment.complete"]  # each applied once
    assert results == [False, True]


def test_a_replay_from_an_older_position_applies_once(reactor, settings, org):
    org.stream_head = 2
    org.add(make_event(3, "a.B.Created", "x"))
    run(reactor, settings, org)
    settings.state_file.write_text(json.dumps({"org": ORG, "position": 0}))  # as after a crash or a restore
    run(reactor, settings, org)
    assert len(org.received_keys) == 2 and len(set(org.received_keys)) == 1
    assert org.applied_names() == ["entities.Entity.create"]


def test_a_lost_response_is_retried_with_the_same_key(reactor, settings, org):
    org.lose_response_once.add("entities.Entity.create")  # applied, but the answer never arrives
    with org.session() as session:
        assert reactor.runner(settings, session).handle(make_event(3, "a.B.Created", "x"))
    assert len(org.received_keys) == 2 and len(set(org.received_keys)) == 1
    assert org.applied_names() == ["entities.Entity.create"]


# -- outcomes, retries, dead letters -------------------------------------------------------


def test_registration_and_needs():
    r: Reactor[Settings] = Reactor("x")

    @r.on("a.B.Created", "a.B.Renamed", needs=["a:read", "a:write"])
    def one(ctx, event): ...

    @r.on("c.D.Created", needs=["a:read"])
    def two(ctx, event): ...

    assert r.event_types == ["a.B.Created", "a.B.Renamed", "c.D.Created"]
    assert r.needs() == {"a:read": ["one", "two"], "a:write": ["one"]}
    with pytest.raises(ValueError, match="already has a rule named 'one'"):
        r.on("e.F.G")(one)


def test_grants():
    assert grants(["*"], "tasks:write")
    assert grants(["tasks:*"], "tasks:write")
    assert not grants(["tasks:read", "task:*"], "tasks:write")


def test_skip_and_transient_errors(settings, org, caplog):
    r: Reactor[Settings] = Reactor("acme.flaky")
    calls: list[int] = []

    @r.on("a.B.Created")
    def lagging(ctx: Context[Settings], event) -> None:
        calls.append(1)
        if len(calls) < 6:  # more than max_attempts: an unavailable org is never parked
            raise ProblemError.of(ProblemCode.PROJECTION_LAGGING, "behind")

    @r.on("a.B.Created")
    def skipping(ctx, event) -> None:
        raise Skip("nothing to do")

    with caplog.at_level(logging.INFO, logger="acme.flaky"), org.session() as session:
        runner = r.runner(settings, session)
        assert runner.handle(make_event(1, "a.B.Created"))
    assert len(calls) == 6 and len(runner.dead_letters) == 0
    assert "org unavailable" in caplog.text and "skipped: nothing to do" in caplog.text


def test_a_poison_event_is_parked_and_the_reactor_moves_on(settings, org, caplog):
    r: Reactor[Settings] = Reactor("acme.poison")
    seen: list[int] = []

    @r.on("a.B.Created")
    def picky(ctx: Context[Settings], event) -> None:
        seen.append(event.position)
        if event.data.get("poison"):
            raise ValueError("cannot handle this one")

    org.stream_head = 0
    org.add(make_event(1, "a.B.Created", data={"poison": True}))
    org.add(make_event(2, "a.B.Created"))
    run(r, settings, org)
    assert seen == [1, 1, 1, 2]  # max_attempts=3, then the next event
    assert json.loads(settings.state_file.read_text())["position"] == 2
    (letter,) = DeadLetters(settings.dead_letter_file, ORG).entries()
    assert (letter.rule, letter.event.position, letter.attempts) == ("picky", 1, 3)
    assert "ValueError: cannot handle this one" in letter.error
    assert "parked in" in caplog.text


def test_dead_letters_list_retry_and_drop(settings, org, capsys):
    r: Reactor[Settings] = Reactor("acme.retry")
    broken = {"yes": True}

    @r.on("a.B.Created")
    def sometimes(ctx: Context[Settings], event) -> None:
        if broken["yes"]:
            raise RuntimeError("bug")
        ctx.command("entities.Entity.create", {"type": "task", "code": event.event_id})

    letters = DeadLetters(settings.dead_letter_file, ORG)
    letters.park("sometimes", make_event(1, "a.B.Created", event_id="E1"), "RuntimeError: bug", 3)
    letters.park("sometimes", make_event(2, "a.B.Created", event_id="E2"), "RuntimeError: bug", 3)
    assert dead_letters_list(settings) == 2
    assert "E1" in capsys.readouterr().out

    with org.session() as session:
        assert dead_letters_retry(r, settings, ["E1"], session=session) == (0, 1)  # still broken
        assert DeadLetters(settings.dead_letter_file, ORG).select(["E1"])[0].attempts == 4
        broken["yes"] = False
        assert dead_letters_retry(r, settings, ["E1"], session=session) == (1, 0)
    assert org.received_keys == [idempotency_key_for("acme.retry", "sometimes", "E1", 0)]
    assert dead_letters_drop(settings, ["E2"]) == 1
    assert len(DeadLetters(settings.dead_letter_file, ORG)) == 0


def test_refused_credentials_and_permissions_are_fatal(reactor, settings, org):
    with org.session(token="wrong") as session, pytest.raises(Fatal, match="refused the reactor"):
        reactor.runner(settings, session)
    org.fail["/commands"] = [403]
    with org.session() as session, pytest.raises(Fatal, match="refused the reactor"):
        reactor.runner(settings, session).handle(make_event(1, "a.B.Created"))


def test_stop_while_retrying_does_not_checkpoint(settings, org):
    r: Reactor[Settings] = Reactor("acme.down")
    settings.backoff_start = settings.backoff_max = 10

    @r.on("a.B.Created")
    def down(ctx, event) -> None:
        raise ProblemError.of(ProblemCode.PROJECTION_LAGGING, "behind")

    org.stream_head = 2
    org.add(make_event(3, "a.B.Created"))
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    with org.session() as session:
        r.run(settings, session=session, stop=stop, reconnect_delay=0.01)
    # not the event: the next run resumes just before it
    assert json.loads(settings.state_file.read_text())["position"] == 2


# -- check ---------------------------------------------------------------------------------


def test_check_reports_missing_permissions_and_event_types(reactor, settings, org, capsys):
    org.event_types = ["a.B.Created"]
    with org.session() as session:
        assert check(reactor, settings, session=session)
        out = capsys.readouterr().out
        assert f"actor   {ACTOR}" in out and "ready" in out
        org.permissions = ["a:read"]
        org.event_types = []
        assert not check(reactor, settings, session=session)
    out = capsys.readouterr().out
    assert "MISSING  entities:write" in out and "MISSING  event type a.B.Created" in out and "not ready" in out


# -- traces --------------------------------------------------------------------------------


def test_the_rule_continues_the_event_trace(reactor, settings, org):
    pytest.importorskip("opentelemetry")
    trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"
    event = make_event(1, "a.B.Created", traceparent=f"00-{trace_id}-00f067aa0ba902b7-01")
    with org.session() as session:
        reactor.runner(settings, session).handle(event)
    (sent,) = org.traceparents
    assert sent is not None and sent.split("-")[1] == trace_id


# -- typed events (V3-D66) ----------------------------------------------------------------------


def test_a_rule_on_an_event_class_gets_the_typed_event(settings, org):
    from rx_fakes import make_event
    from tgzr.orgs.contract import DomainEvent

    class Renamed(DomainEvent):
        TOPIC = "a.B.Renamed"
        code: str

    r: Reactor[Settings] = Reactor("acme.typed")
    got: list = []

    @r.on(Renamed, "a.B.Created", needs=["a:read"])
    def both(ctx, event) -> None:
        got.append(event)

    assert r.event_types == ["a.B.Created", "a.B.Renamed"]
    renamed = make_event(4, "a.B.Renamed", "x").model_copy(update={"data": {"code": "SH020"}})
    created = make_event(5, "a.B.Created", "x")
    with org.session() as session:
        runner = r.runner(settings, session)
        assert runner.handle(renamed) and runner.handle(created)
    assert isinstance(got[0], Renamed) and got[0].code == "SH020" and got[0].stored.position == 4
    assert got[1] is created  # a name: the stored event, as before
    with pytest.raises(TypeError, match="event class"):
        r.on(str)  # type: ignore[arg-type]
