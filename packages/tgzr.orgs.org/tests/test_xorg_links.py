"""Links between orgs (cross-org.md "Tests (M7 acceptance)"), with live orgs.

- linking orgs with different issuers is refused;
- a handshake without A's approval of the shared groups never shares members;
- derived memberships follow A's group changes;
- the auto-accept policy; revocation from either side; the link principal.
"""

from __future__ import annotations

import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.tasks.server
from org_conftest import ISSUER
from xorg_helpers import derived_roles, link, put_in_group, remove_from_group, settle, start_org, wait_until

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
    r = a.post("/links", {"target_url": b.url, "shared_groups": []})
    assert r.status_code == 409, r.text
    assert "different issuers is refused" in r.json()["detail"]
    assert a.org.links.org.link_book.all() == []
    # Calling B directly with a token of A's issuer is refused by B too.
    token = issuer.token(sub="org-a", aud=b.audience, extra={"email": None, "email_verified": None})
    body = {"link_id": "0" * 36, "requester_url": a.url}
    r = b.http.post(b.url + "/links/requests", json=body, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401
    assert "another identity provider" in r.json()["detail"]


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


def test_without_a_approving_the_shared_groups_no_member_is_shared(orgs):
    a, b = orgs("a"), orgs("b")
    put_in_group(a, "compositors", "carol")
    put_in_group(a, "leads", "lea")
    # A's admin approved sharing 'compositors' only: B cannot derive 'leads'.
    r = a.post("/links", {"target_url": b.url, "shared_groups": ["compositors"]})
    link_id = r.json()["id"]
    bad = {"derived_membership": [{"remote_group": "leads", "local_group": "vendor-leads"}]}
    r = b.post(f"/links/{link_id}/accept", bad)
    assert r.status_code == 400 and "did not agree to share" in r.json()["detail"], r.text
    # A link with no shared group never shares anyone, even if B asks.
    r = a.post("/links", {"target_url": b.url})
    other = r.json()["id"]
    r = b.post(f"/links/{other}/accept", {"derived_membership": [{"remote_group": "compositors", "local_group": "x"}]})
    assert r.status_code == 400
    # A answers the shared-members call with the approved groups only.
    ok = b.post(
        f"/links/{link_id}/accept", {"derived_membership": [{"remote_group": "compositors", "local_group": "vc"}]}
    )
    assert ok.status_code == 200, ok.text
    wait_until(lambda: a.org.link_book.get(link_id).state == "established")
    token = b.org.links.peer_token(a.url)
    shared = a.http.get(a.url + f"/links/{link_id}/members", headers={"Authorization": f"Bearer {token}"}).json()
    assert shared == {"groups": {"compositors": [f"{ISSUER}|carol"]}}
    assert derived_roles(b, "lea") == frozenset()
    # Nobody else may read A's shared members.
    r = a.http.get(a.url + f"/links/{link_id}/members", headers=b.headers("b-admin"))
    assert r.status_code in (401, 403)


def test_derived_memberships_follow_a_group_changes(orgs):
    a, b = orgs("a"), orgs("b")
    put_in_group(a, "compositors", "carol")
    accept = {"derived_membership": [{"remote_group": "compositors", "local_group": "vendor-compositors"}]}
    link_id = link(a, b, shared_groups=["compositors"], accept=accept)
    role = f"org:link:{link_id}#compositors"
    wait_until(lambda: role in derived_roles(b, "carol"), what="carol derived in B")
    # Carol signs in to B without an invitation: membership kind "derived".
    me = b.get("/me", sub="carol").json()
    assert me["kind"] == "user" and "vendor-compositors" in me["groups"]
    # A adds dave: B derives him at the next event; A removes carol: B drops her.
    put_in_group(a, "compositors", "dave")
    wait_until(lambda: role in derived_roles(b, "dave"), what="dave derived in B")
    remove_from_group(a, "compositors", "carol")
    wait_until(lambda: not derived_roles(b, "carol"), what="carol dropped in B")
    assert b.get("/me", sub="carol").status_code == 403
    rows = b.query("links.derived_members").json()["result"]
    assert {r["subject"] for r in rows} == {f"{ISSUER}|dave"}


def test_auto_accept_policy_accepts_with_default_grants(orgs):
    a, s = orgs("a"), orgs("s")
    s.org.seed_entity_types()
    pool = s.run("entities.Entity", "create", {"type": "project", "code": "POOL"}).aggregate_id
    policy = {
        "auto_accept": ["*"],
        "default_grants": {
            "relations": [{"object": f"entity:{pool}", "relation": "contributor"}],
            "derived_membership": [{"remote_group": "staff", "local_group": "partners"}],
        },
    }
    assert s.command("links.Policy.set", policy).status_code == 200
    wait_until(lambda: s.query("links.policy").json()["result"]["auto_accept"] == ["*"], what="the policy")
    link_id = link(a, s, shared_groups=[])  # no accept call: the policy accepted at once
    row = s.org.links.get(link_id)
    assert row.state == "established"
    # The derived group was not shared by A: the default grant is narrowed to what A allowed.
    assert row.grants.derived_membership == []
    assert [g.object for g in row.grants.relations] == [f"entity:{pool}"]


@pytest.mark.parametrize("side", ["target", "requester"])
def test_unlinking_from_either_side_removes_tuples_and_members(orgs, side):
    a, b = orgs("a"), orgs("b")
    b.org.seed_entity_types()
    project = b.run("entities.Entity", "create", {"type": "project", "code": "P"}).aggregate_id
    put_in_group(a, "compositors", "carol")
    accept = {
        "relations": [{"object": f"entity:{project}", "relation": "viewer"}],
        "derived_membership": [{"remote_group": "compositors", "local_group": "vc"}],
    }
    link_id = link(a, b, shared_groups=["compositors"], accept=accept)
    wait_until(lambda: derived_roles(b, "carol"), what="carol derived")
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
    assert derived_roles(b, "carol") == frozenset()
    assert b.get("/me", sub="carol").status_code == 403
    tuples = b.query("access.who", {"object": "group:vc"}).json()["result"]
    assert tuples == []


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
    r = a.post("/links", {"target_url": b.url, "shared_groups": []})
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
    r = a.post("/links", {"target_url": b.url, "shared_groups": []})
    assert r.status_code == 409, r.text
    assert "a-admin is a member of this org" in r.json()["detail"]
    me = a.get("/me").json()
    assert me["kind"] == "user" and me["permissions"]  # A's admin still is A's admin


def test_a_refused_request_reaches_the_requester(orgs):
    a, b = orgs("a"), orgs("b")
    r = a.post("/links", {"target_url": b.url, "shared_groups": []})
    link_id = r.json()["id"]
    assert a.org.links.get(link_id).state == "pending"
    r = b.post(f"/links/{link_id}/refuse", {"reason": "no thanks"})
    assert r.status_code == 200, r.text
    wait_until(lambda: a.org.links.get(link_id).state == "refused", what="the refusal on the requesting side")
    assert not b.org.link_book.is_former_peer(ISSUER, "org-a")  # A may ask again later


def test_one_established_link_per_pair_of_orgs(orgs):
    a, b = orgs("a"), orgs("b")
    link(a, b, accept={})
    r = b.post("/links", {"target_url": a.url, "shared_groups": []})  # the other direction
    assert r.status_code == 409, r.text
    assert "already linked with that org" in r.json()["detail"]
