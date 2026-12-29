"""People who share a home (V3-D94): one client process belongs to one person, their documents and
files are theirs, and nothing of one reaches the other."""

from __future__ import annotations

import base64
import json

import pytest
from nc_helpers import FakeAgent, client_runtime, wait_until
from nc_live import *  # noqa: F403
from nicegui.testing import User
from tgzr.edge.nice_client.agent import ClientAgent
from tgzr.edge.nice_client.cli import _once
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.person import PersonTokens
from tgzr.edge.nice_client.session import AnotherPerson, ClientSession
from tgzr.edge.nice_client.ui import build_ui, prepare
from tgzr.orgs.connect import StaticToken, person_of
from tgzr.orgs.contract.builtins import user_documents

ORG = "https://org.test"


def jwt(sub: str, iss: str = "https://id.test") -> str:
    body = base64.urlsafe_b64encode(json.dumps({"iss": iss, "sub": sub}).encode()).decode().rstrip("=")
    return f"h.{body}.s"


def client(url, issuer, sub, home):
    rt = client_runtime(url, issuer.token(sub=sub), agent=FakeAgent(), home=home)
    prepare(rt)
    build_ui(rt)
    assert rt.session is not None and rt.session.signed_in()
    return rt


def close(rt) -> None:
    rt.document_sync.cancel()
    rt.document_push.stop()
    rt.live.stop()


def test_a_second_person_in_the_home_gets_nothing_of_the_first(nc_live, org, issuer, tmp_path):
    from org_conftest import add_member

    url, ids = nc_live
    add_member(org, "carol")  # may see no entity at all
    secret = EntityRef(ids["PX"], "project", "PX", "PX", "Secret film")
    a = client(url, issuer, "alice", tmp_path)
    a.context.set(secret)
    assert a.document_sync.run().ok
    close(a)

    c = client(url, issuer, "carol", tmp_path)
    assert c.context.entity is None and c.context.recent == []
    assert c.document_sync.run().ok
    assert c.session.q(user_documents.list_documents, {}) == []  # and none became carol's on the org
    close(c)
    assert "Secret film" not in "".join(p.read_text() for p in c.apps_dir().rglob("*") if p.is_file())

    again = client(url, issuer, "alice", tmp_path)  # alice's are still there, before any sync
    assert again.context.entity == secret
    close(again)


def test_files_kept_before_people_had_their_own_are_not_read(nc_live, issuer, tmp_path):
    """Nobody can tell whose they were. The org has the documents of each."""
    url, _ids = nc_live
    probe = client_runtime(url, issuer.token(sub="alice"), home=tmp_path)
    old = probe.computer_apps_dir() / "manage" / "documents" / "context.json"
    old.parent.mkdir(parents=True)
    stored = {"entity": {"id": "x", "type": "project", "code": "OLD"}, "recent": []}
    old.write_text(json.dumps({"content": stored, "deleted": False, "sync": {"revision": None, "dirty": True}}))
    a = client(url, issuer, "alice", tmp_path)
    assert a.context.entity is None
    close(a)
    assert old.exists()  # left where it is


def test_another_person_s_token_is_never_used():
    asked: list[int] = []
    tokens = StaticToken(jwt("alice"))
    guarded = PersonTokens(tokens, person_of(jwt("alice")), lambda: asked.append(1))
    assert guarded.access_token() == jwt("alice") and not asked
    for other in (jwt("carol"), jwt("alice", "https://other-id.test"), "opaque"):
        tokens._token = other
        with pytest.raises(AnotherPerson):
            guarded.access_token()
    assert len(asked) == 3
    nobody = PersonTokens(StaticToken(jwt("alice")), None, lambda: asked.append(1))
    with pytest.raises(AnotherPerson):  # nobody was signed in when the client started
        nobody.access_token()


def test_the_agent_is_asked_once_to_start_the_client_again():
    agent = FakeAgent()
    agent.extra["/clients/restart"] = lambda _body: (202, {"restarting": True})
    start = _once(ClientAgent(agent.client(), ORG).restart)
    for _ in range(5):
        start()
    wait_until(lambda: agent.ops("/clients/restart"))
    start()
    assert agent.ops("/clients/restart") == [{"org": ORG}]


def test_the_session_says_somebody_else_signed_in():
    seen: list[bool] = []
    tokens = StaticToken(jwt("alice"))
    s = ClientSession(ORG, PersonTokens(tokens, person_of(jwt("alice")), lambda: None))
    s.on_change = seen.append
    assert s.signed_in() and not s.another_person
    tokens._token = jwt("carol")
    assert not s.signed_in() and s.another_person and seen == [True, False]

    refusing = FakeAgent()  # the agent says it first
    refused = {"error": "somebody else", "code": "signed_in_as_another"}
    refusing.extra["/tokens/org.test"] = lambda _body: (401, refused)
    from tgzr.edge.agent.client import BrokerTokenSource

    s = ClientSession(ORG, BrokerTokenSource(refusing.client(), ORG))
    assert not s.signed_in() and s.another_person


def test_an_older_agent_tells_who_by_the_token():
    assert FakeAgent(jwt("alice")).client().person(ORG) == person_of(jwt("alice"))
    newer = FakeAgent(None)
    newer.extra["/person"] = lambda _body: (200, {"person": "a1"})
    assert newer.client().person(ORG) == "a1" and not newer.ops("/tokens/org.test")


async def test_the_page_says_tgzr_opens_again(user: User, nc_live, issuer):
    url, _ids = nc_live
    rt = client_runtime(url, issuer.token(sub="alice"), agent=FakeAgent())
    prepare(rt)
    build_ui(rt)
    tokens = rt.session.tokens
    rt.session.tokens = PersonTokens(tokens, rt.person, lambda: None)
    tokens._token = issuer.token(sub="carol")
    await user.open("/")
    await user.should_see(marker="another-person", retries=60)
    await user.should_not_see(marker="sign-in")
    close(rt)
