"""The two cross-org goals' acceptance scenarios (cross-org.md), with stand-ins.

Goal 1, the production org: a production org for a show, where the studio's and the
vendor's people are invited members (V3-D38: people are never linked).
Goal 2, TGZR Points: the stand-in service org (module :mod:`xorg_points`), with a studio
org and a shop org linked to it, and open membership for people.

The products are not built here (V3-D25): these tests prove the core's
primitives make them possible. Goal 1's scenario 3 (publisher policy) is in
``tgzr.edge.agent``'s tests (``test_agent_xorg.py``); goal 2's scenario 3 is
split: the org side (the declared connection, the person's own access) here, the
broker in the agent's tests.
"""

from __future__ import annotations

import threading

import httpx
import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.tasks.server
import xorg_points
from org_conftest import ISSUER
from xorg_helpers import link, put_in_group, settle, start_org, wait_until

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


def invite(live, sub: str) -> str:
    """The org's admin invites ``sub`` by email (D52), with no role; the first sign-in binds them."""
    r = live.command("org.Member.invite", {"email": f"{sub}@test.example", "roles": []})
    assert r.status_code == 200, r.text
    assert live.get("/me", sub=sub).status_code == 200  # first sign-in: the invitation is claimed
    return r.json()["aggregate_id"]


# -- goal 1: the production org ---------------------------------------------------------------


@pytest.fixture
def production(orgs):
    prod = orgs("prod", entity_template="empty")
    for name, parents in (("project", ["org"]), ("episode", ["project"]), ("task", ["episode"])):
        prod.run("entities.EntityType", "define", {"name": name, "title": name, "allowed_parents": parents})
    show = prod.run("entities.Entity", "create", {"type": "project", "code": "SHOW"}).aggregate_id
    ids = {"show": show}
    for ep in ("EP03", "EP04"):
        ids[ep] = prod.run("entities.Entity", "create", {"type": "episode", "code": ep, "parent_id": show}).aggregate_id
        ids[f"{ep}/comp"] = prod.run(
            "entities.Entity", "create", {"type": "task", "code": "comp", "parent_id": ids[ep]}
        ).aggregate_id
    # The studio's supervisor and the vendor's compositor are invited, into the production org's groups.
    members = {"sup": invite(prod, "sup"), "bob": invite(prod, "bob")}
    put_in_group(prod, "studio-production", "sup")
    put_in_group(prod, "vendor-compositors", "bob")
    # The production org's access rules: the vendor's compositors contribute to episode 3; the
    # studio's supervisors view everything.
    prod.run("access.Tuple", "grant", {"object": f"entity:{ids['EP03']}", "relation": "contributor",
                                       "subject": "group:vendor-compositors#member"})  # fmt: skip
    prod.run("access.Tuple", "grant", {"object": f"entity:{show}", "relation": "viewer",
                                       "subject": "group:studio-production#member"})  # fmt: skip
    settle(prod)
    return prod, ids, members


def codes(live, sub, parent=None):
    r = live.query("entities.children", {"parent_id": parent} if parent else {}, sub=sub)
    assert r.status_code == 200, r.text
    return sorted(row["code"] for row in r.json()["result"])


def test_goal1_invited_compositor_sees_episode_3_only(production):
    prod, ids, _ = production
    me = prod.get("/me", sub="bob").json()
    assert me["kind"] == "user" and "vendor-compositors" in me["groups"]
    assert codes(prod, "bob", ids["show"]) == ["EP03"]
    assert codes(prod, "bob", ids["EP03"]) == ["comp"]
    assert codes(prod, "bob", ids["EP04"]) == []
    # An ordinary member: the tasks board shows him episode 3's task, nothing else.
    r = prod.query("tasks.board", {"include_done": True}, sub="bob")
    assert r.status_code == 200, r.text
    assert [row["id"] for row in r.json()["result"]] == [ids["EP03/comp"]]
    # The studio's supervisor sees everything.
    assert codes(prod, "sup", ids["show"]) == ["EP03", "EP04"]


def test_goal1_compositor_completes_episode_3_task_and_is_refused_on_episode_4(production):
    prod, ids, _ = production
    r = prod.command("tasks.Assignment.complete", {}, ids["EP03/comp"], sub="bob")
    assert r.status_code == 200, r.text
    r = prod.command("tasks.Assignment.complete", {}, ids["EP04/comp"], sub="bob")
    assert r.status_code == 403
    assert r.json()["object"] == f"entity:{ids['EP04/comp']}"
    # A supervisor (viewer) cannot complete either.
    assert prod.command("tasks.Assignment.complete", {}, ids["EP03/comp"], sub="sup").status_code == 403


def test_goal1_removing_the_compositor_ends_access_at_once_and_stops_open_streams(production):
    prod, ids, members = production
    frames: list[str] = []
    opened = threading.Event()

    def listen() -> None:
        with (
            httpx.Client(timeout=30) as http,
            http.stream("GET", prod.url + "/events/stream", headers=prod.headers("bob")) as r,
        ):
            for line in r.iter_lines():
                opened.set()
                frames.append(line)
                if "tgzr.access_revoked" in line:
                    return

    t = threading.Thread(target=listen, daemon=True)
    t.start()
    assert opened.wait(10)
    # The contract ends: the production org's admin removes the vendor's compositor.
    r = prod.command("org.Member.remove", {}, members["bob"])
    assert r.status_code == 200, r.text
    wait_until(lambda: prod.get("/me", sub="bob").status_code == 403, what="bob refused")
    t.join(timeout=10)
    assert any("tgzr.access_revoked" in f for f in frames), frames
    # The studio's supervisor is untouched.
    assert codes(prod, "sup", ids["show"]) == ["EP03", "EP04"]


# -- goal 2: TGZR Points --------------------------------------------------------------------------


@pytest.fixture
def points(orgs):
    svc = orgs("points", modules=[xorg_points.module], trusted_publishers={"tests": "https://pkgs.test/simple"})
    studio, shop = orgs("studio"), orgs("shop")
    pool = svc.run("entities.Entity", "create", {"type": "project", "code": "POOL"}).aggregate_id
    # The service org accepts any org at once (no manual action), as an issuer on its pool,
    # with a service connection for the points client.
    policy = {
        "auto_accept": ["*"],
        "default_grants": {
            "relations": [{"object": f"entity:{pool}", "relation": "contributor"}],
            "connections": [{"for_app": "points_client"}],
        },
    }
    assert svc.command("links.Policy.set", policy).status_code == 200
    wait_until(lambda: svc.query("links.policy").json()["result"]["auto_accept"], what="policy")
    # Open membership: any person of the issuer joins at first sign-in, with the role 'public'.
    assert svc.command("org.Role.create", {"name": "public", "permissions": []}).status_code == 200
    wait_until(lambda: "public" in svc.org.roles.snapshot(), what="the role 'public'")
    r = svc.command("org.Membership.set_policy", {"open": True, "roles": ["public"]})
    assert r.status_code == 200, r.text
    links = {
        "studio": link(studio, svc, connections=["points_client"]),
        "shop": link(shop, svc),
    }
    svc.run("points.Issuer", "set_quota", {"actor": f"{ISSUER}|org-studio", "quota": 100})
    return svc, studio, shop, pool, links


def as_org(org_live, target):
    """Headers for ``org_live`` acting as an org at ``target`` (its org identity)."""
    return {"Authorization": f"Bearer {org_live.org.links.peer_token(target.url)}"}


def org_command(org_live, target, name, payload, **headers):
    body = {"command": name, "payload": payload}
    return target.http.post(target.url + "/commands", json=body, headers={**as_org(org_live, target), **headers})


def test_goal2_issuer_quota_with_the_core_issuer_identity(points):
    svc, studio, _shop, pool, _ = points
    mia = f"{ISSUER}|mia"
    r = org_command(studio, svc, "points.Issuer.grant", {"pool": pool, "member": mia, "amount": 60})
    assert r.status_code == 200, r.text
    r = org_command(studio, svc, "points.Issuer.grant", {"pool": pool, "member": mia, "amount": 50})
    assert r.status_code == 400 and "quota exceeded" in r.text
    # The event records which org granted (the link principal's actor), and names the person.
    events = [e for e in svc.org.store.read(after=0, limit=1000) if e.event_type == "points.Issuer.Granted"]
    assert [(e.actor, e.data["member"]) for e in events] == [(f"{ISSUER}|org-studio", mia)]


def test_goal2_a_person_spends_their_own_points_once_per_idempotency_key(points):
    svc, _studio, shop, pool, _ = points
    mia = f"{ISSUER}|mia"
    payload = {"pool": pool, "member": mia, "amount": 30}
    # Mia was never invited: open membership lets her in, with her own identity.
    first = svc.command("points.Wallet.spend", payload, sub="mia", headers={"Idempotency-Key": "purchase-42"})
    again = svc.command("points.Wallet.spend", payload, sub="mia", headers={"Idempotency-Key": "purchase-42"})
    assert first.status_code == again.status_code == 200, first.text
    assert again.headers.get("Idempotent-Replayed") == "true"
    assert again.json()["events"] == first.json()["events"]
    spent = [e for e in svc.org.store.read(after=0, limit=1000) if e.event_type == "points.Wallet.Spent"]
    assert len(spent) == 1 and spent[0].data["charged_by"] == mia
    # She is an ordinary member now (the book follows the projection: wait for it).
    member = wait_until(lambda: svc.org.member_book.by_identity(ISSUER, "mia"), what="mia as a member")
    assert member.roles == ("public",)
    # Balances may go negative; she reads hers with her own identity.
    wait_until(
        lambda: svc.query("points.balance", {"member": mia}, sub="mia").json()["result"]["balance"] == -30,
        what="the balance",
    )
    # Nobody spends another person's points: not another person, not a linked org.
    assert svc.command("points.Wallet.spend", payload, sub="tom").status_code == 400
    assert org_command(shop, svc, "points.Wallet.spend", payload).status_code == 403


def test_goal2_the_connection_is_declared_and_the_person_reads_their_balance(points):
    svc, studio, shop, pool, links = points
    # A member of the studio asks (the answer is the same for any member).
    r = studio.http.get(studio.url + "/queries/edge_requirements/edge_requirements" + EDGE, headers=studio.headers())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("result", body)["connections"] == [{"org": svc.url, "for_app": "points_client"}]
    # The shop asked for no connection: none declared.
    r = shop.http.get(shop.url + "/queries/edge_requirements/edge_requirements" + EDGE, headers=shop.headers())
    rb = r.json()
    assert rb.get("result", rb)["connections"] == []
    # With the token the broker hands out (the person's own identity at the service org), the
    # app reads her balance: open membership lets her in without an invitation.
    r = svc.query("points.balance", {"member": f"{ISSUER}|mia"}, sub="mia")
    assert r.status_code == 200, r.text
    assert r.json()["result"]["balance"] == 0


def test_goal2_unlinking_stops_grants_at_once(points):
    svc, studio, _shop, pool, links = points
    mia = f"{ISSUER}|mia"
    r = org_command(studio, svc, "points.Issuer.grant", {"pool": pool, "member": mia, "amount": 10})
    assert r.status_code == 200, r.text
    r = studio.post(f"/links/{links['studio']}/revoke", {"reason": "left"})
    assert r.status_code == 200, r.text
    wait_until(lambda: svc.org.link_book.get(links["studio"]).state == "revoked", what="revoked in the service org")
    r = org_command(studio, svc, "points.Issuer.grant", {"pool": pool, "member": mia, "amount": 10})
    assert r.status_code == 403, r.text
    # The connection is no longer declared either.
    r = studio.http.get(studio.url + "/queries/edge_requirements/edge_requirements" + EDGE, headers=studio.headers())
    body = r.json()
    assert body.get("result", body)["connections"] == []
