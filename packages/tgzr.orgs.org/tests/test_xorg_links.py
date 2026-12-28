"""Links between orgs (cross-org.md "Tests (M7 acceptance)"), with live orgs.

A link lets an org act as an org in another org (the link principal); people are never
linked (V3-D38).

- linking orgs with different issuers is refused;
- the handshake, the link principal, the auto-accept policy, revocation from either side;
- a linked org is its address, and proves it with its key (V3-D90): read at that address, or
  confirmed by the two admins with a code when the address cannot be reached.
"""

from __future__ import annotations

import json
import time

import jwt
import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.tasks.server
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from org_conftest import ISSUER
from sqlalchemy import text
from tgzr.orgs.org import peers
from tgzr.orgs.org.builtin import links as links_module
from tgzr.orgs.org.builtin.links import address_problem
from tgzr.orgs.org.modules import CommandRejected
from tgzr.orgs.org.service_tokens import ServiceTokens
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


def ask(target, requester=None, *, url="", token="", **body):
    """``POST /links/requests`` sent by hand: from ``requester``, or with another ``url`` or ``token``."""
    url = url or requester.url
    if not token:
        token = requester.org.service_tokens.org_token(url, target.url)
    body = {"link_id": f"{time.monotonic_ns():036d}", "requester_url": url, "issuer": ISSUER, **body}
    return target.http.post(target.url + "/links/requests", json=body, headers={"Authorization": f"Bearer {token}"})


def test_linking_orgs_with_different_issuers_is_refused(orgs, issuer):
    a = orgs("a")
    b = orgs("b", oidc_issuer="https://other-issuer.test")
    r = a.post("/links", {"target_url": b.url})
    assert r.status_code == 409, r.text
    assert "different issuers is refused" in r.json()["detail"]
    assert a.org.link_book.all() == []
    # Calling B directly is refused by B too.
    r = ask(b, a, issuer=ISSUER)
    assert r.status_code == 409, r.text
    assert "different issuers is refused" in r.json()["detail"]
    assert b.org.link_book.all() == []


def test_handshake_records_both_sides_and_grants_the_link_principal(orgs):
    a, b = orgs("a"), orgs("b")
    b.org.seed_entity_types()
    project = b.run("entities.Entity", "create", {"type": "project", "code": "SHOW"}).aggregate_id
    grants = {"relations": [{"object": f"entity:{project}", "relation": "viewer"}]}
    link_id = link(a, b, accept=grants)
    out = a.org.links.get(link_id)
    assert (out.direction, out.state, out.peer_url) == ("outgoing", "established", b.url)
    inc = b.org.links.get(link_id)
    assert (inc.direction, inc.state, inc.peer_url) == ("incoming", "established", a.url)
    assert not (out.by_code or inc.by_code)
    # A, acting as an org with its own key, reads B's project, and nothing else.
    token = a.org.links.peer_token(b.url)
    h = {"Authorization": f"Bearer {token}"}
    me = b.http.get(b.url + "/me", headers=h).json()
    assert (me["kind"], me["issuer"], me["subject"]) == ("link", "tgzr-org", a.url)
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


# -- by address: whoever answers there is that org (V3-D90) -------------------------------------


def test_a_person_cannot_send_a_link_request_in_an_orgs_name(orgs, issuer):
    a, b = orgs("a"), orgs("b")
    b.run("links.Policy", "set", {"auto_accept": [a.url]})  # A would be accepted at once
    r = ask(b, a, token=issuer.token(sub="mallory", aud=b.audience))
    assert r.status_code == 409, r.text
    assert "not signed by the org at" in r.json()["detail"]
    assert b.org.link_book.all() == []


def test_another_org_cannot_claim_a_requesters_url(orgs):
    a, b, c = orgs("a"), orgs("b"), orgs("c")
    for token in (
        c.org.service_tokens.org_token(a.url, b.url),  # C's key, A's address
        c.org.service_tokens.org_token(c.url, b.url),  # C's own token
        a.org.service_tokens.org_token(a.url, c.url),  # A's token for C, which C passes on
        a.org.service_tokens.sign_statement("links", b.url, {"sub": a.url, "exp": time.time() + 60}, issuer=a.url),
        a.org.service_tokens.issue("svc")[0],
        "nonsense",
    ):
        r = ask(b, a, token=token)
        assert r.status_code == 409 and "not signed by the org at" in r.json()["detail"], r.text
    assert b.org.link_book.all() == []
    assert ask(b, a).status_code == 200


def test_what_a_linked_orgs_token_opens(orgs):
    a, b, c = orgs("a"), orgs("b"), orgs("c")
    link(a, b, accept={})

    def me(token: str) -> int:
        return b.http.get(b.url + "/me", headers={"Authorization": f"Bearer {token}"}).status_code

    tokens = a.org.service_tokens
    assert me(tokens.org_token(a.url, b.url)) == 200
    assert me(tokens.org_token(a.url, c.url)) == 401  # for another org
    assert me(c.org.service_tokens.org_token(c.url, b.url)) == 401  # an org that is not linked
    assert me(c.org.service_tokens.org_token(a.url, b.url)) == 401  # another key
    assert me(b.org.service_tokens.org_token(b.url, b.url)) == 401  # B is not linked with itself
    old = {"iss": a.url, "sub": a.url, "aud": b.url, "iat": 1, "exp": 2}
    head = {"kid": tokens.kid, "typ": "tgzr-org+jwt"}
    assert me(jwt.encode(old, tokens._key, algorithm="EdDSA", headers=head)) == 401  # expired
    # Nothing else that A signs is a token of A here, nor the other way round.
    assert me(tokens.sign_statement("points", b.url, {"sub": a.url}, issuer=a.url)) == 401
    assert me(tokens.issue("svc")[0]) == 401


def _new_key(live) -> None:
    old = live.org.service_tokens
    live.org.service_tokens = ServiceTokens(Ed25519PrivateKey.generate(), issuer=old.issuer)


def test_a_replaced_key_is_read_again_at_the_address(orgs, monkeypatch):
    monkeypatch.setattr(peers, "KEYS_RETRY", 0.0)
    a, b = orgs("a"), orgs("b")
    link(a, b, accept={})
    before = a.org.links.peer_token(b.url)

    def me(token: str) -> int:
        return b.http.get(b.url + "/me", headers={"Authorization": f"Bearer {token}"}).status_code

    assert me(before) == 200
    _new_key(a)
    assert me(a.org.links.peer_token(b.url)) == 200
    assert me(before) == 401  # the former key opens nothing any more


def test_an_org_is_asked_at_its_own_address(orgs):
    a, b = orgs("a"), orgs("b", public_url="https://b.example")
    r = a.post("/links", {"target_url": b.url})
    assert r.status_code == 409 and "its address is https://b.example: ask that address" in r.json()["detail"]
    c = orgs("c", public_url=None)
    r = a.post("/links", {"target_url": c.url})
    assert r.status_code == 409 and "it has none (PUBLIC_URL)" in r.json()["detail"]
    r = c.post("/links", {"target_url": a.url})
    assert r.status_code == 409 and "this org has no public address" in r.json()["detail"]
    r = a.post("/links", {"target_url": a.url})
    assert r.status_code == 409 and "with itself" in r.json()["detail"]
    for bad in (
        "ftp://x.example",
        "not a url",
        "https://u:p@x.example",
        "https://x.example/?q=1",
        "https://x\n.example",
    ):
        assert a.post("/links", {"target_url": bad}).status_code == 422, bad
    assert a.org.link_book.all() == c.org.link_book.all() == []


def test_an_address_proves_an_org_only_with_https_or_on_one_computer():
    assert address_problem("https://a.example", "https://b.example") is None
    assert address_problem("http://127.0.0.1:8080", "http://localhost:8081") is None
    assert address_problem("http://127.0.0.1:8080") is None  # to ask an org of this computer
    assert "not an https address" in (address_problem("http://a.example") or "")
    for url, own in (
        ("http://a.example", "https://b.example"),
        ("http://192.168.0.5:8080", "http://127.0.0.1:8080"),
        ("http://127.0.0.1:8080", "https://b.example"),  # the other org's computer, not this one
        ("http://localhost.example", "http://127.0.0.1:8080"),
    ):
        assert "not an https address" in (address_problem(url, own) or ""), url


def test_a_refused_request_reaches_the_requester(orgs):
    a, b = orgs("a"), orgs("b")
    r = a.post("/links", {"target_url": b.url})
    link_id = r.json()["id"]
    assert a.org.links.get(link_id).state == "pending"
    r = b.post(f"/links/{link_id}/refuse", {"reason": "no thanks"})
    assert r.status_code == 200, r.text
    wait_until(lambda: a.org.links.get(link_id).state == "refused", what="the refusal on the requesting side")
    assert a.org.links.get(link_id).reason == "no thanks"
    assert a.post("/links", {"target_url": b.url}).status_code == 200  # A may ask again


def test_one_established_link_per_pair_of_orgs(orgs):
    a, b = orgs("a"), orgs("b")
    link_id = link(a, b, accept={})
    for x, y in ((a, b), (b, a)):  # again, and the other direction
        r = x.post("/links", {"target_url": y.url})
        assert r.status_code == 409, r.text
        assert "already linked with" in r.json()["detail"]
    assert ask(b, a).status_code == 409  # B checks it too
    # Two requests: only one is accepted.
    a.post(f"/links/{link_id}/revoke", {})
    wait_until(lambda: b.org.link_book.get(link_id).state == "revoked", what="revoked on B")
    first, second = (a.post("/links", {"target_url": b.url}).json()["id"] for _ in range(2))
    assert b.post(f"/links/{first}/accept", {}).status_code == 200
    r = b.post(f"/links/{second}/accept", {})
    assert r.status_code == 400 and "already linked with" in r.json()["detail"], r.text


def test_requests_waiting_are_limited(orgs, monkeypatch):
    monkeypatch.setattr(links_module, "MAX_PENDING", 2)
    a, b = orgs("a"), orgs("b")
    key = a.org.service_tokens.public_key
    assert [ask(b, a, key=key).status_code for _ in range(3)] == [200, 200, 409]
    assert ask(b, a).status_code == 200  # the other way has its own room


def test_the_answer_of_an_unknown_address_is_limited(orgs, monkeypatch):
    """Anyone may make this org read the keys at an address of their choice."""
    a, b, c = orgs("a"), orgs("b"), orgs("c")
    monkeypatch.setattr(peers, "MAX_KEPT", 1)
    assert ask(b, a).status_code == ask(b, c).status_code == 200
    assert list(b.org.peers._keys) == [c.url]
    monkeypatch.setattr(peers, "MAX_ANSWER", 10)
    r = ask(b, a)
    assert r.status_code == 409 and "cannot read the key" in r.json()["detail"]


# -- with a code: the org asked cannot reach the asking one (V3-D90) -----------------------------


@pytest.fixture
def studio(orgs):
    """An org nobody can call, and an org it wants to link with."""
    return orgs("studio", public_url="https://studio.invalid"), orgs("service")


def _by_code(studio, service, **kw):
    r = studio.post("/links", {"target_url": service.url, "by_code": True, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_an_org_that_cannot_be_reached_is_told_to_ask_with_a_code(studio):
    a, b = studio
    r = a.post("/links", {"target_url": b.url})
    assert r.status_code == 409, r.text
    assert "cannot read the key of the org at https://studio.invalid" in r.json()["detail"]
    assert "ask again with a code" in r.json()["detail"]
    assert b.org.link_book.all() == []
    # Neither side waits for the other: the request is over, and says why.
    [row] = [a.org.links.get(x.id) for x in a.org.link_book.all()]
    assert row.state == "refused" and "with a code" in row.reason


def test_the_two_admins_confirm_a_link_with_a_code(studio):
    a, b = studio
    b.run("links.Policy", "set", {"auto_accept": ["*"]})  # never for a request with a code
    b.org.seed_entity_types()
    project = b.run("entities.Entity", "create", {"type": "project", "code": "SHOW"}).aggregate_id
    asked = _by_code(a, b, connections=["points_client"])
    link_id, code = asked["id"], asked["code"]
    assert asked["state"] == "pending" and len(code) == 9
    [row] = b.query("links.links").json()["result"]
    assert (row["state"], row["by_code"], row["peer_url"]) == ("pending", True, "https://studio.invalid")
    assert row["code"] == ""  # B's admin must get it from A's
    assert code not in b.get("/events?after=0&limit=1000").text
    token = {"Authorization": f"Bearer {a.org.links.peer_token(b.url)}"}
    assert b.http.get(b.url + "/me", headers=token).status_code == 401  # nothing before it is accepted
    grants = {
        "relations": [{"object": f"entity:{project}", "relation": "viewer"}],
        "connections": [{"for_app": "points_client"}],
    }
    r = b.post(f"/links/{link_id}/accept", grants)
    assert r.status_code == 400 and "needs the code" in r.json()["detail"]
    r = b.post(f"/links/{link_id}/accept", {**grants, "code": "AAAA-AAAA"})
    assert r.status_code == 400 and "not the code of this request" in r.json()["detail"]
    assert b.org.links.get(link_id).state == "pending"
    typed = code.lower().replace("-", " ")
    r = b.post(f"/links/{link_id}/accept", {**grants, "code": typed})
    assert r.status_code == 200, r.text
    # B cannot tell A: A asks by itself.
    assert a.org.links.get(link_id).state == "pending"
    a.org.links.follow(established=False)
    row = a.org.links.get(link_id)
    assert (row.state, row.code) == ("established", "")
    assert [c.for_app for c in row.grants.connections] == ["points_client"]
    me = b.http.get(b.url + "/me", headers=token).json()
    assert (me["kind"], me["subject"]) == ("link", "https://studio.invalid")
    # What A's modules state is checked with the same key: its address is never asked.
    said = a.org.commands.module_context("directory").sign_statement(b.url, {"n": 1})
    ctx = b.org.commands.module_context("directory")
    assert ctx.verify_statement(said, org="https://studio.invalid", module="directory")["n"] == 1


def test_the_code_of_one_request_does_not_open_another(studio, orgs):
    """An impostor asks in the studio's name: the code its real admin reads is not theirs."""
    a, b = studio
    mallory = orgs("mallory", public_url="https://studio.invalid")
    theirs, real = _by_code(mallory, b), _by_code(a, b)
    assert b.post(f"/links/{theirs['id']}/accept", {"code": real["code"]}).status_code == 400
    assert b.post(f"/links/{real['id']}/accept", {"code": real["code"]}).status_code == 200
    headers = {"Authorization": f"Bearer {mallory.org.links.peer_token(b.url)}"}
    assert b.http.get(b.url + "/me", headers=headers).status_code == 401
    # Nor can it end the studio's link, or read where it stands.
    assert b.http.post(f"{b.url}/links/{real['id']}/revoked", json={}, headers=headers).status_code == 401
    assert b.http.get(f"{b.url}/links/{real['id']}", headers=headers).status_code == 401
    # The key must sign the request it comes with.
    key = a.org.service_tokens.public_key
    r = ask(b, url="https://studio.invalid", token=headers["Authorization"][7:], key=key)
    assert r.status_code == 409 and "not signed by the org at" in r.json()["detail"]


@pytest.mark.parametrize("answer", ["refuse", "revoke"])
def test_an_org_that_cannot_be_reached_learns_the_end_by_asking(studio, answer):
    a, b = studio
    asked = _by_code(a, b)
    if answer == "revoke":
        assert b.post(f"/links/{asked['id']}/accept", {"code": asked["code"]}).status_code == 200
        a.org.links.follow()
    assert b.post(f"/links/{asked['id']}/{answer}", {}).status_code == 200
    a.org.links.follow()
    assert a.org.links.get(asked["id"]).state == ("refused" if answer == "refuse" else "revoked")
    r = b.post(f"/links/{asked['id']}/refresh")
    assert r.status_code == 200  # over: nobody to ask


def test_an_org_linked_with_a_code_unlinks_and_a_new_key_ends_the_link(studio):
    a, b = studio
    asked = _by_code(a, b)
    b.post(f"/links/{asked['id']}/accept", {"code": asked["code"]})
    a.org.links.follow()
    r = b.post(f"/links/{asked['id']}/refresh")
    assert r.status_code == 409 and "cannot be called from here" in r.json()["detail"]
    old = a.org.service_tokens
    _new_key(a)
    headers = {"Authorization": f"Bearer {a.org.links.peer_token(b.url)}"}
    assert b.http.get(b.url + "/me", headers=headers).status_code == 401
    a.org.service_tokens = old
    assert a.post(f"/links/{asked['id']}/revoke", {}).status_code == 200
    assert b.org.links.get(asked["id"]).state == "revoked"
    headers = {"Authorization": f"Bearer {a.org.links.peer_token(b.url)}"}
    r = b.http.get(b.url + "/me", headers=headers)
    assert r.status_code == 403 and "was revoked" in r.text


def test_the_org_follows_the_links_made_with_a_code_by_itself(studio, monkeypatch):
    monkeypatch.setattr(links_module, "FOLLOW_PENDING", 0.1)
    a, b = studio
    a.org.links.stop()
    a.org.links.start()
    asked = _by_code(a, b)
    b.post(f"/links/{asked['id']}/accept", {"code": asked["code"]})
    wait_until(lambda: a.org.links.get(asked["id"]).state == "established", what="A to ask B")


def test_a_code_is_only_for_a_request_that_has_one(orgs):
    a, b = orgs("a"), orgs("b")
    link_id = a.post("/links", {"target_url": b.url}).json()["id"]
    with pytest.raises(CommandRejected, match="with a code"):
        a.run("links.Link", "record_code", {"code": "ABCD-EFGH"}, link_id)
    assert ask(b, a, key="tooshort").status_code == 422


# -- upgrade from 1.0.0 --------------------------------------------------------------------------


def test_links_made_before_1_1_go_on_after_the_upgrade(orgs):
    """1.0.0 (up to 0.401) had no migrations, other columns, and events without the new fields."""
    a, b = orgs("a"), orgs("b")
    link_id = link(a, b, accept={})
    with b.org.engine.begin() as conn:
        for table in ("links_links", "links_policy", "alembic_version_links"):
            conn.execute(text(f"DROP TABLE {table}"))
        conn.execute(text("CREATE TABLE links_links (id VARCHAR(64) PRIMARY KEY, peer_subject VARCHAR(255))"))
        conn.execute(text("CREATE TABLE links_policy (id VARCHAR(64) PRIMARY KEY)"))
        conn.execute(text("UPDATE installed_modules SET version = '1.0.0' WHERE namespace = 'links'"))
        rows = conn.execute(text("SELECT position, data FROM events WHERE event_type = 'links.Link.Requested'")).all()
        for position, data in rows:
            data = json.loads(data)
            for new in ("by_code", "peer_key", "code_hash"):
                del data[new]
            data["peer_subject"] = "org-a"
            conn.execute(
                text("UPDATE events SET data = :d WHERE position = :p"), {"d": json.dumps(data), "p": position}
            )
    assert "upgraded links 1.0.0 -> 1.1.0, rebuilt links.links" in b.org.migrate()
    b.org.link_book.refresh(blocking=True)
    row = b.org.links.get(link_id)
    assert (row.state, row.peer_url, row.by_code) == ("established", a.url, False)
    headers = {"Authorization": f"Bearer {a.org.links.peer_token(b.url)}"}
    assert b.http.get(b.url + "/me", headers=headers).json()["kind"] == "link"
