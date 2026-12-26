"""Links between orgs (cross-org.md "Tests (M7 acceptance)"), with live orgs.

A link lets an org act as an org in another org (the link principal); people are never
linked (V3-D38).

- linking orgs with different issuers is refused;
- the handshake, the link principal, the auto-accept policy, revocation from either side;
- the handshake binds identities to real tokens.
"""

from __future__ import annotations

import httpx
import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.tasks.server
from org_conftest import ISSUER
from pydantic import SecretStr
from xorg_helpers import link, put_in_group, settle, start_org, wait_until

MODULES = [tgzr.orgs.modules.directory.server.module, tgzr.orgs.modules.tasks.server.module]


@pytest.fixture
def orgs(tmp_path, issuer):
    started = []

    def make(name: str, **kw):
        live = start_org(tmp_path, issuer, name, MODULES, **kw)
        started.append(live)
        return live

    yield make
    for live in reversed(started):
        live.stop()


def test_linking_orgs_with_different_issuers_is_refused(orgs, issuer):
    a = orgs("a")
    b = orgs("b", oidc_issuer="https://other-issuer.test")
    r = a.post("/links", {"target_url": b.url})
    assert r.status_code == 409, r.text
    assert "different issuers is refused" in r.json()["detail"]
    assert a.org.links.org.link_book.all() == []
    # Calling B directly with a token of A's issuer is refused by B too.
    token = issuer.token(sub="org-a", aud=b.audience, extra={"email": None, "email_verified": None})
    body = {"link_id": "0" * 36, "requester_url": a.url}
    r = b.http.post(b.url + "/links/requests", json=body, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401
    assert "another identity provider" in r.json()["detail"]


class _Provider(httpx.HTTPTransport):
    """The issuer's token endpoint, with resource indicators (RFC 8707): the token is for the
    requested ``resource``, or for the client itself without one. Other hosts: the network."""

    def __init__(self, issuer) -> None:
        super().__init__()
        self.issuer = issuer

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if not str(request.url).startswith(ISSUER):
            return super().handle_request(request)
        if request.url.path.endswith("/openid-configuration"):
            return httpx.Response(200, json={"issuer": ISSUER, "token_endpoint": f"{ISSUER}/token"})
        form = dict(httpx.QueryParams(request.read().decode()))
        assert (form["grant_type"], form["client_secret"]) == ("client_credentials", "s3cret")
        client = form["client_id"]
        token = self.issuer.token(
            sub=client, aud=form.get("resource", client), extra={"email": None, "email_verified": None}
        )
        return httpx.Response(200, json={"access_token": token, "expires_in": 300})


def test_orgs_link_with_client_credentials_for_the_peer_as_resource(orgs, issuer):
    a, b = orgs("a"), orgs("b")
    for live in (a, b):
        live.org.settings.org_client_secret = SecretStr("s3cret")
        live.org.links.http = httpx.Client(timeout=15, transport=_Provider(issuer))
        live.org.links.token = live.org.links._client_credentials_token
    link_id = link(a, b, accept={})
    assert a.org.links.get(link_id).state == b.org.links.get(link_id).state == "established"
    assert b.org.links.get(link_id).peer_subject == "org-a"


def test_handshake_records_both_sides_and_grants_the_link_principal(orgs):
    a, b = orgs("a"), orgs("b")
    b.org.seed_entity_types()
    project = b.run("entities.Entity", "create", {"type": "project", "code": "SHOW"}).aggregate_id
    grants = {"relations": [{"object": f"entity:{project}", "relation": "viewer"}]}
    link_id = link(a, b, accept=grants)
    out = a.org.links.get(link_id)
    assert (out.direction, out.state, out.peer_subject) == ("outgoing", "established", "org-b")
    inc = b.org.links.get(link_id)
    assert (inc.direction, inc.state, inc.peer_subject) == ("incoming", "established", "org-a")
    # A, acting as an org with its own identity, reads B's project, and nothing else.
    token = a.org.links.peer_token(b.url)
    h = {"Authorization": f"Bearer {token}"}
    me = b.http.get(b.url + "/me", headers=h).json()
    assert me["kind"] == "link"
    for obj, allowed in ((f"entity:{project}", True), ("org:self", False)):
        q = {"query": "access.check", "params": {"permission": "entities:read", "object": obj}}
        r = b.http.post(b.url + "/queries", json=q, headers=h)
        assert r.status_code == 200, r.text
        assert r.json()["result"]["allowed"] is allowed, r.text
    r = b.http.post(
        b.url + "/commands",
        json={"command": "entities.Entity.rename", "aggregate_id": project, "payload": {"code": "X"}},
        headers=h,
    )
    assert r.status_code == 403


def test_a_link_never_makes_the_linked_orgs_people_members(orgs):
    a, b = orgs("a"), orgs("b")
    b.org.seed_entity_types()
    project = b.run("entities.Entity", "create", {"type": "project", "code": "SHOW"}).aggregate_id
    put_in_group(a, "compositors", "carol")
    link(a, b, accept={"relations": [{"object": f"entity:{project}", "relation": "viewer"}]})
    # Carol is in A's group, but not a member of B: B invites her if she is to work there.
    assert b.get("/me", sub="carol").status_code == 403
    # B cannot grant "the linked org's group" either: there are no cross-org usersets.
    r = b.command(
        "access.Tuple.grant",
        {"object": f"entity:{project}", "relation": "viewer", "subject": "org:link:abcdef12#compositors"},
    )
    assert r.status_code in (400, 422), r.text
    assert "a linked org has no members in this org" in r.text


def test_auto_accept_policy_accepts_with_default_grants(orgs):
    a, s = orgs("a"), orgs("s")
    s.org.seed_entity_types()
    pool = s.run("entities.Entity", "create", {"type": "project", "code": "POOL"}).aggregate_id
    policy = {
        "auto_accept": ["*"],
        "default_grants": {
            "relations": [{"object": f"entity:{pool}", "relation": "contributor"}],
        },
    }
    assert s.command("links.Policy.set", policy).status_code == 200
    wait_until(lambda: s.query("links.policy").json()["result"]["auto_accept"] == ["*"], what="the policy")
    link_id = link(a, s)  # no accept call: the policy accepted at once, no manual action in S
    row = s.org.links.get(link_id)
    assert row.state == "established"
    assert [g.object for g in row.grants.relations] == [f"entity:{pool}"]


@pytest.mark.parametrize("side", ["target", "requester"])
def test_unlinking_from_either_side_removes_the_link_principals_access(orgs, side):
    a, b = orgs("a"), orgs("b")
    b.org.seed_entity_types()
    project = b.run("entities.Entity", "create", {"type": "project", "code": "P"}).aggregate_id
    accept = {"relations": [{"object": f"entity:{project}", "relation": "viewer"}]}
    link_id = link(a, b, accept=accept)
    settle(b)
    who = b.query("access.who", {"object": f"entity:{project}"}).json()["result"]
    assert f"org:link:{link_id}" in {h["subject"] for h in who}
    revoker = b if side == "target" else a
    r = revoker.post(f"/links/{link_id}/revoke", {"reason": "contract ended"})
    assert r.status_code == 200, r.text
    wait_until(lambda: b.org.link_book.get(link_id).state == "revoked", what="revoked on B")
    wait_until(lambda: a.org.link_book.get(link_id).state == "revoked", what="revoked on A")
    settle(b)
    who = b.query("access.who", {"object": f"entity:{project}"}).json()["result"]
    assert f"org:link:{link_id}" not in {h["subject"] for h in who}
    # A, acting as an org, is refused at once.
    token = a.org.links.peer_token(b.url)
    assert b.http.get(b.url + "/me", headers={"Authorization": f"Bearer {token}"}).status_code == 403


# -- the handshake binds identities to real tokens (M7 review) ----------------------------------


def _incoming(b, token: str, requester_url: str, link_id: str = "1" * 36):
    body = {"link_id": link_id, "requester_url": requester_url}
    return b.http.post(b.url + "/links/requests", json=body, headers={"Authorization": f"Bearer {token}"})


def test_a_person_cannot_send_a_link_request_in_an_orgs_name(orgs, issuer):
    a, b = orgs("a"), orgs("b")
    b.run("links.Policy", "set", {"auto_accept": [a.url]})  # A would be accepted at once
    mallory = issuer.token(sub="mallory", aud=b.audience)
    r = _incoming(b, mallory, a.url)
    assert r.status_code == 409, r.text
    assert "does not publish mallory as its org identity" in r.json()["detail"]
    assert b.org.link_book.all() == []
    # mallory is not locked out of B either: a refused request records nothing
    assert not b.org.link_book.is_former_peer(ISSUER, "mallory")


def test_another_org_cannot_claim_a_requesters_url(orgs, issuer):
    a, b, _c = orgs("a"), orgs("b"), orgs("c")
    org_c = issuer.token(sub="org-c", aud=b.audience, extra={"email": None, "email_verified": None})
    r = _incoming(b, org_c, a.url)  # C's real client, A's URL
    assert r.status_code == 409 and "does not publish org-c" in r.json()["detail"]


def test_a_member_cannot_be_turned_into_a_link_peer(orgs, issuer):
    a, b = orgs("a"), orgs("b")
    # a-admin is a member of A; B (malicious) answers that it *is* a-admin and proves it with
    # its own real token: A refuses, the subjects differ.
    b.org.settings.org_client_subject = "a-admin"
    b.run("links.Policy", "set", {"auto_accept": ["*"]})
    r = a.post("/links", {"target_url": b.url})
    assert r.status_code == 409, r.text
    assert "names another client than its answer" in r.json()["detail"]
    # ... and B does not keep a link A never established
    wait_until(
        lambda: not any(lk.state == "established" for lk in b.org.link_book.all()),
        what="the target to drop the refused link",
    )
    # Even with a proof naming a-admin (an issuer would never sign that for B's client),
    # A refuses to let a link take over its member's identity.
    b.org.links.token = lambda audience: issuer.token(
        sub="a-admin", aud=audience, extra={"email": None, "email_verified": None}
    )
    r = a.post("/links", {"target_url": b.url})
    assert r.status_code == 409, r.text
    assert "a-admin is a member of this org" in r.json()["detail"]
    me = a.get("/me").json()
    assert me["kind"] == "user" and me["permissions"]  # A's admin still is A's admin


def test_a_refused_request_reaches_the_requester(orgs):
    a, b = orgs("a"), orgs("b")
    r = a.post("/links", {"target_url": b.url})
    link_id = r.json()["id"]
    assert a.org.links.get(link_id).state == "pending"
    r = b.post(f"/links/{link_id}/refuse", {"reason": "no thanks"})
    assert r.status_code == 200, r.text
    wait_until(lambda: a.org.links.get(link_id).state == "refused", what="the refusal on the requesting side")
    assert not b.org.link_book.is_former_peer(ISSUER, "org-a")  # A may ask again later


def test_one_established_link_per_pair_of_orgs(orgs):
    a, b = orgs("a"), orgs("b")
    link(a, b, accept={})
    r = b.post("/links", {"target_url": a.url})  # the other direction
    assert r.status_code == 409, r.text
    assert "already linked with that org" in r.json()["detail"]
