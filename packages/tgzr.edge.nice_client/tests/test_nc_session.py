"""The client's ``OrgSession``: tokens from the broker, the client's
exceptions, the client API 2 shims."""

from __future__ import annotations

import json

import httpx
import pytest
from nc_helpers import FakeAgent
from tgzr.edge.agent.client import BrokerTokenSource
from tgzr.edge.nice_client.agent import ClientAgent
from tgzr.edge.nice_client.session import ClientSession, NotAMember, NotSignedIn, OrgUnavailable, QueryFailed
from tgzr.orgs.connect import StaticToken

ORG = "https://org.test"


def org_transport(seen: list[httpx.Request], status: int = 200, body: dict | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if status != 200:
            return httpx.Response(status, json=body or {}, headers={"content-type": "application/problem+json"})
        if request.url.path == "/queries":
            return httpx.Response(200, json={"position": 3, "result": [{"q": json.loads(request.content)}]})
        if request.url.path == "/commands":
            return httpx.Response(200, json={"command_id": "c1", "aggregate_id": "a1", "position": 4, "version": 1})
        return httpx.Response(200, json={"subject": "alice"})

    return httpx.MockTransport(handler)


def session(seen, **kw) -> ClientSession:
    return ClientSession(ORG, StaticToken("t"), httpx.Client(transport=org_transport(seen, **kw)), retries=0)


def test_tokens_come_from_the_broker():
    agent = FakeAgent(token="from-broker")
    seen: list[httpx.Request] = []
    s = ClientSession(ORG, BrokerTokenSource(agent.client(), ORG), httpx.Client(transport=org_transport(seen)))
    assert s.signed_in()
    s.me()
    assert seen[-1].headers["authorization"] == "Bearer from-broker"
    assert any(p.startswith("/tokens/") for _m, p, _b in agent.calls)


def test_no_broker_session_is_not_signed_in():
    agent = FakeAgent(token=None)
    changes: list[bool] = []
    s = ClientSession(ORG, BrokerTokenSource(agent.client(), ORG), httpx.Client(transport=org_transport([])))
    s.on_change = changes.append
    assert not s.signed_in()
    with pytest.raises(NotSignedIn):
        s.c("x.Y.z", {})


def test_sign_in_and_out_ask_the_agent():
    agent = FakeAgent()
    ca = ClientAgent(agent.client(), ORG)
    s = ClientSession(ORG, StaticToken("t"), httpx.Client(transport=org_transport([])), agent=ca)
    s.sign_in()
    s.sign_out()
    assert [p for _m, p, _b in agent.calls] == ["/signin", "/signout"]
    assert agent.ops("/signin") == [{"org": ORG}]


def test_another_person_signing_in_is_not_taken_for_the_one_before():
    ca = ClientAgent(FakeAgent().client(), ORG)
    s = ClientSession(ORG, StaticToken("t"), httpx.Client(transport=org_transport([])), agent=ca)
    assert s.me_known is None
    first = s.me_cached()
    assert s.me_known is first
    s.sign_in()  # with no sign-out before
    assert s.me_known is None and s.me_cached() is not first
    s.sign_out()
    assert s.me_known is None


@pytest.mark.parametrize(
    ("status", "code", "exc"),
    [
        (403, "membership_required", NotAMember),
        (403, "permission_denied", QueryFailed),
        (422, "validation", QueryFailed),
        (500, None, OrgUnavailable),
        (503, "lock_unavailable", OrgUnavailable),
    ],
)
def test_problems_become_client_exceptions(status, code, exc):
    from tgzr.orgs.contract import PROBLEM_BASE

    body = {
        "type": f"{PROBLEM_BASE}{code}" if code else "about:blank",
        "status": status,
        "title": "t",
        "detail": "the detail",
    }
    with pytest.raises(exc):
        session([], status=status, body=body).q("x.y", {})


def test_transport_errors_are_org_unavailable():
    def boom(request):
        raise httpx.ConnectError("no")

    s = ClientSession(ORG, StaticToken("t"), httpx.Client(transport=httpx.MockTransport(boom)), retries=0)
    with pytest.raises(OrgUnavailable, match="cannot be reached"):
        s.q("x.y", {})
