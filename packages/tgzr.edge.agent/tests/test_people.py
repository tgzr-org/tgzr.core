"""People who share a home (V3-D94): what the agent started belongs to who was signed in then."""

from __future__ import annotations

import base64
import json
import sys
import time

import pytest
from starlette.testclient import TestClient
from test_clients import ORG, manager  # noqa: F401
from tgzr.edge.agent import AgentClient, AgentError
from tgzr.edge.agent.server import build_server
from tgzr.orgs.connect import Tokens, person_of

USER = "user-secret-for-tests"


def tokens(sub: str, expires_at: float = 9e12) -> Tokens:
    body = base64.urlsafe_b64encode(json.dumps({"iss": "https://id.test", "sub": sub}).encode()).decode().rstrip("=")
    return Tokens(access_token=f"h.{body}.s", expires_at=expires_at, refresh_token="r")


ALICE, CAROL = person_of(tokens("alice").access_token), person_of(tokens("carol").access_token)


@pytest.fixture
def sign_in(agent, monkeypatch):
    """Sign ``sub`` in to ORG, as the browser sign-in does."""
    who: list[str] = []

    class Connection:
        def login(self, **_how):
            agent.broker.store.save(ORG, tokens(who[-1]))
            return tokens(who[-1])

    monkeypatch.setattr(agent.broker, "connection", lambda org: Connection())

    def go(sub: str) -> None:
        who.append(sub)
        agent.broker.sign_in(ORG, connected=False)

    return go


@pytest.fixture
def http(agent):
    server, _ = build_server(agent.home, agent=agent, port=45997, secret=USER)
    return TestClient(server.config.app, base_url="http://127.0.0.1:45997")


def as_process(http, secret: str) -> AgentClient:
    return AgentClient("http://127.0.0.1:45997", secret, http=http)


def wait(check, timeout: float = 5) -> None:
    end = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


def test_who_is_signed_in_is_known_without_the_network(agent, sign_in):
    assert agent.broker.person(ORG) is None
    agent.broker.store.save(ORG, tokens("alice", expires_at=0))  # expired: still alice's
    assert agent.broker.person(ORG + "/") == ALICE != CAROL
    sign_in("carol")
    assert agent.broker.person(ORG) == CAROL
    agent.broker.sign_out(ORG)
    assert agent.broker.person(ORG) is None


def test_somebody_else_s_sign_in_starts_the_client_again_once(manager, agent, sign_in, http):  # noqa: F811
    sign_in("alice")
    c = manager.start(ORG)
    first = as_process(http, c.secret)
    assert c.person == ALICE and first.person(ORG) == ALICE and person_of(first.token(ORG)) == ALICE
    agent.broker.sign_out(ORG)
    sign_in("alice")  # the same person again: the same client
    time.sleep(0.4)
    assert len(manager.popen.calls) == 1

    agent.broker.sign_out(ORG)
    sign_in("carol")
    with pytest.raises(AgentError) as e:  # alice's client never gets carol's token
        first.token(ORG)
    assert e.value.status == 401 and e.value.code == "signed_in_as_another"
    first._json("POST", "/clients/restart", {"org": ORG})  # the client asks too
    wait(lambda: len(manager.popen.calls) == 2 and c.state == "running")
    time.sleep(0.4)
    assert len(manager.popen.calls) == 2 and c.person == CAROL
    assert person_of(as_process(http, c.secret).token(ORG)) == CAROL
    with pytest.raises(AgentError):  # its secret is gone with it
        first.person(ORG)


def test_somebody_who_signs_in_while_the_client_restarts_gets_theirs(manager, sign_in):  # noqa: F811
    sign_in("alice")
    c = manager.start(ORG)
    spawn, during = manager.popen, []

    def slow(argv, env, **kw):  # carol signs in while alice's client starts again (an update)
        proc = spawn(argv, env, **kw)
        if not during:
            during.append(1)
            sign_in("carol")
        return proc

    manager.popen = slow
    manager.restart_in_background(ORG)
    wait(lambda: c.person == CAROL and c.state == "running")
    assert len(spawn.calls) == 3


def test_a_client_started_for_nobody_starts_again_at_the_sign_in(manager, sign_in):  # noqa: F811
    c = manager.start(ORG)
    assert c.person == ""
    sign_in("alice")
    wait(lambda: c.person == ALICE and c.state == "running")


def test_a_run_and_its_output_stay_with_who_started_it(manager, agent, sign_in, http):  # noqa: F811
    sign_in("alice")
    alice = as_process(http, manager.start(ORG).secret)
    code = "import time; print('for alice'); time.sleep(30)"
    run = alice.spawn({"org": ORG, "entity_id": "", "argv": [sys.executable, "-c", code]})
    secret = agent._processes[run["id"]].secret
    try:
        assert [r["id"] for r in alice.processes()] == [run["id"]]
        assert person_of(as_process(http, secret).token(ORG)) == ALICE

        sign_in("carol")
        with pytest.raises(AgentError) as e:  # alice's client starts nothing as carol
            alice.spawn({"org": ORG, "entity_id": "", "argv": [sys.executable, "-c", "pass"]})
        assert e.value.code == "signed_in_as_another"
        with pytest.raises(AgentError) as e:  # nor does what alice started act as carol
            as_process(http, secret).token(ORG)
        assert e.value.code == "signed_in_as_another"
        wait(lambda: manager.client(ORG).person == CAROL and manager.client(ORG).state == "running")
        carol = as_process(http, manager.client(ORG).secret)
        assert carol.processes() == []
        for ask in (f"/processes/{run['id']}", f"/processes/{run['id']}/output"):
            with pytest.raises(AgentError) as e:
                carol._json("GET", ask)
            assert e.value.status == 404
        assert [r["id"] for r in as_process(http, USER).processes()] == [run["id"]]  # the command line
    finally:
        agent.terminate(run["id"])
