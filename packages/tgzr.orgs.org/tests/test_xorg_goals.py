"""The two cross-org goals' acceptance scenarios (cross-org.md), with stand-ins.

Goal 1, the production org: studio A, vendor B and production org P.
Goal 2, TGZR Points: the stand-in service org S (module :mod:`xorg_points`), A and B.

The products are not built here (V3-D25): these tests prove the core's
primitives make them possible. Goal 1's scenario 3 (publisher policy) is in
``tgzr.edge.agent``'s tests (``test_agent_xorg.py``); goal 2's scenario 3 is
split: the org side (the declared connection) here, the broker in the agent's tests.
"""

from __future__ import annotations

import json
import threading

import httpx
import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.tasks.server
import xorg_points
from org_conftest import ISSUER, add_member
from xorg_helpers import derived_roles, link, put_in_group, settle, start_org, wait_until

EDGE = "?client=tgzr.edge.nice_client==3.0.0&python_version=3.12&python_platform=x86_64-pc-windows-msvc"
MODULES = [tgzr.orgs.modules.directory.server.module, tgzr.orgs.modules.tasks.server.module]


@pytest.fixture
def orgs(tmp_path, issuer):
    started = []

    def make(name: str, modules=MODULES, **kw):
        live = start_org(tmp_path, issuer, name, modules, **kw)
        started.append(live)
        return live

    yield make
    for live in reversed(started):
        live.stop()


# -- goal 1: the production org ---------------------------------------------------------------


@pytest.fixture
def production(orgs):
    a, b, p = orgs("studio"), orgs("vendor"), orgs("prod", entity_template="empty")
    for name, parents in (("project", ["org"]), ("episode", ["project"]), ("task", ["episode"])):
        p.run("entities.EntityType", "define", {"name": name, "title": name, "allowed_parents": parents})
    show = p.run("entities.Entity", "create", {"type": "project", "code": "SHOW"}).aggregate_id
    ids = {"show": show}
    for ep in ("EP03", "EP04"):
        ids[ep] = p.run("entities.Entity", "create", {"type": "episode", "code": ep, "parent_id": show}).aggregate_id
        ids[f"{ep}/comp"] = p.run(
            "entities.Entity", "create", {"type": "task", "code": "comp", "parent_id": ids[ep]}
        ).aggregate_id
    put_in_group(a, "production", "sup")  # A's supervisor
    put_in_group(b, "compositors", "bob")  # B's compositor
    # A and B link to P, sharing one group each; P derives them into its own groups.
    ab = {
        "a": link(
            a,
            p,
            shared_groups=["production"],
            accept={"derived_membership": [{"remote_group": "production", "local_group": "studio-production"}]},
        ),
        "b": link(
            b,
            p,
            shared_groups=["compositors"],
            accept={"derived_membership": [{"remote_group": "compositors", "local_group": "vendor-compositors"}]},
        ),
    }
    # P's own access rules: B's compositors contribute to episode 3; A's supervisors view everything.
    p.run("access.Tuple", "grant", {"object": f"entity:{ids['EP03']}", "relation": "contributor",
                                    "subject": "group:vendor-compositors#member"})  # fmt: skip
    p.run("access.Tuple", "grant", {"object": f"entity:{show}", "relation": "viewer",
                                    "subject": "group:studio-production#member"})  # fmt: skip
    wait_until(lambda: derived_roles(p, "bob") and derived_roles(p, "sup"), what="derived members in P")
    settle(p)
    return a, b, p, ids, ab


def codes(live, sub, parent=None):
    r = live.query("entities.children", {"parent_id": parent} if parent else {}, sub=sub)
    assert r.status_code == 200, r.text
    return sorted(row["code"] for row in r.json()["result"])


def test_goal1_compositor_signs_in_without_invitation_and_sees_episode_3_only(production):
    a, b, p, ids, _ = production
    me = p.get("/me", sub="bob")
    assert me.status_code == 200, me.text
    assert "vendor-compositors" in me.json()["groups"]
    assert p.org.member_book.by_identity(ISSUER, "bob") is None  # never invited
    assert codes(p, "bob", ids["show"]) == ["EP03"]
    assert codes(p, "bob", ids["EP03"]) == ["comp"]
    assert codes(p, "bob", ids["EP04"]) == []
    # A derived member is in its group only, not "every member" of P (V3-D37): P's member
    # directory and access tuples stay closed to him.
    for permission in ("directory:read", "access:read"):
        r = p.query("access.check", {"permission": permission, "object": "org:self"}, sub="bob")
        assert r.status_code == 200, r.text
        assert r.json()["result"]["allowed"] is False, permission
    # A's supervisor sees everything.
    assert codes(p, "sup", ids["show"]) == ["EP03", "EP04"]


def test_goal1_compositor_completes_episode_3_task_and_is_refused_on_episode_4(production):
    a, b, p, ids, _ = production
    r = p.command("tasks.Assignment.complete", {}, ids["EP03/comp"], sub="bob")
    assert r.status_code == 200, r.text
    r = p.command("tasks.Assignment.complete", {}, ids["EP04/comp"], sub="bob")
    assert r.status_code == 403
    assert r.json()["object"] == f"entity:{ids['EP04/comp']}"
    # A supervisor (viewer) cannot complete either.
    assert p.command("tasks.Assignment.complete", {}, ids["EP03/comp"], sub="sup").status_code == 403


def test_goal1_revoking_the_link_ends_access_at_once_and_stops_open_streams(production):
    a, b, p, ids, ab = production
    frames: list[str] = []
    opened = threading.Event()

    def listen() -> None:
        with (
            httpx.Client(timeout=30) as http,
            http.stream("GET", p.url + "/events/stream", headers=p.headers("bob")) as r,
        ):
            for line in r.iter_lines():
                opened.set()
                frames.append(line)
                if "tgzr.access_revoked" in line:
                    return

    t = threading.Thread(target=listen, daemon=True)
    t.start()
    assert opened.wait(10)
    # B's own admin ends the contract (unlinking is an event on either side).
    r = b.post(f"/links/{ab['b']}/revoke", {"reason": "contract ended"})
    assert r.status_code == 200, r.text
    wait_until(lambda: p.org.link_book.get(ab["b"]).state == "revoked", what="revoked in P")
    assert p.get("/me", sub="bob").status_code == 403
    t.join(timeout=10)
    assert any("tgzr.access_revoked" in f for f in frames), frames
    # A's link is untouched.
    assert codes(p, "sup", ids["show"]) == ["EP03", "EP04"]


# -- goal 2: TGZR Points --------------------------------------------------------------------------


@pytest.fixture
def points(orgs):
    s = orgs("points", modules=[xorg_points.module], trusted_publishers={"tests": "https://pkgs.test/simple"})
    a, b = orgs("studio"), orgs("shop")
    pool = s.run("entities.Entity", "create", {"type": "project", "code": "POOL"}).aggregate_id
    # The service org accepts any org at once, as an issuer and spender on its pool, with
    # a service connection for the points client.
    policy = {
        "auto_accept": ["*"],
        "default_grants": {
            "relations": [{"object": f"entity:{pool}", "relation": "contributor"}],
            "connections": [{"for_app": "points_client"}],
        },
    }
    assert s.command("links.Policy.set", policy).status_code == 200
    wait_until(lambda: s.query("links.policy").json()["result"]["auto_accept"], what="policy")
    links = {
        "a": link(a, s, connections=["points_client"]),
        "b": link(b, s),
    }
    s.run("points.Issuer", "set_quota", {"actor": f"{ISSUER}|org-studio", "quota": 100})
    add_member(s.org, "mia", iss=ISSUER)  # one person, the same identity in every org
    return s, a, b, pool, links


def as_org(org_live, target):
    """Headers for ``org_live`` acting as an org at ``target`` (its org identity)."""
    return {"Authorization": f"Bearer {org_live.org.links.peer_token(target.url)}"}


def org_command(org_live, target, name, payload, **headers):
    body = {"command": name, "payload": payload}
    return target.http.post(target.url + "/commands", json=body, headers={**as_org(org_live, target), **headers})


def test_goal2_issuer_quota_with_the_core_issuer_identity(points):
    s, a, b, pool, _ = points
    mia = f"{ISSUER}|mia"
    r = org_command(a, s, "points.Issuer.grant", {"pool": pool, "member": mia, "amount": 60})
    assert r.status_code == 200, r.text
    r = org_command(a, s, "points.Issuer.grant", {"pool": pool, "member": mia, "amount": 50})
    assert r.status_code == 400 and "quota exceeded" in r.text
    # The event records which org granted (the link principal's actor).
    events = [e for e in s.org.store.read(after=0, limit=1000) if e.event_type == "points.Issuer.Granted"]
    assert [e.actor for e in events] == [f"{ISSUER}|org-studio"]


def test_goal2_spend_with_the_same_idempotency_key_charges_once(points):
    s, a, b, pool, _ = points
    mia = f"{ISSUER}|mia"
    payload = {"pool": pool, "member": mia, "amount": 30}
    first = org_command(b, s, "points.Wallet.spend", payload, **{"Idempotency-Key": "purchase-42"})
    again = org_command(b, s, "points.Wallet.spend", payload, **{"Idempotency-Key": "purchase-42"})
    assert first.status_code == again.status_code == 200
    assert again.headers.get("Idempotent-Replayed") == "true"
    assert again.json()["events"] == first.json()["events"]
    spent = [e for e in s.org.store.read(after=0, limit=1000) if e.event_type == "points.Wallet.Spent"]
    assert len(spent) == 1 and spent[0].data["charged_by"] == f"{ISSUER}|org-shop"
    # Balances may go negative; the member reads hers in S with her own identity.
    wait_until(
        lambda: s.query("points.balance", {"member": mia}, sub="mia").json()["result"]["balance"] == -30,
        what="the balance",
    )


def test_goal2_the_connection_is_declared_in_a_edge_requirements(points):
    s, a, b, pool, links = points
    # A member of A asks (the answer is the same for any member).
    add_member(a.org, "mia", iss=ISSUER)
    r = a.http.get(a.url + "/queries/edge_requirements/edge_requirements" + EDGE, headers=a.headers("mia"))
    assert r.status_code == 200, r.text
    body = r.json()
    body = body.get("result", body)
    assert body["connections"] == [{"org": s.url, "for_app": "points_client"}]
    # B asked for no connection: none declared.
    add_member(b.org, "mia", iss=ISSUER)
    r = b.http.get(b.url + "/queries/edge_requirements/edge_requirements" + EDGE, headers=b.headers("mia"))
    rb = r.json()
    assert rb.get("result", rb)["connections"] == []
    # With the token the broker hands out (the user's own identity at S), the app reads her balance.
    r = s.query("points.balance", {"member": f"{ISSUER}|mia"}, sub="mia")
    assert r.status_code == 200 and json.loads(r.text)["result"]["balance"] == 0


def test_goal2_unlinking_stops_grants_at_once(points):
    s, a, b, pool, links = points
    mia = f"{ISSUER}|mia"
    assert org_command(a, s, "points.Issuer.grant", {"pool": pool, "member": mia, "amount": 10}).status_code == 200
    r = a.post(f"/links/{links['a']}/revoke", {"reason": "left"})
    assert r.status_code == 200, r.text
    wait_until(lambda: s.org.link_book.get(links["a"]).state == "revoked", what="revoked in S")
    r = org_command(a, s, "points.Issuer.grant", {"pool": pool, "member": mia, "amount": 10})
    assert r.status_code == 403, r.text
    # The connection is no longer declared either.
    add_member(a.org, "mia", iss=ISSUER)
    r = a.http.get(a.url + "/queries/edge_requirements/edge_requirements" + EDGE, headers=a.headers("mia"))
    body = r.json()
    assert body.get("result", body)["connections"] == []
