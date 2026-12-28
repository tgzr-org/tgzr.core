"""The wishes module, with a points org beside it: two live orgs, linked (V3-D89, wishes.md)."""

from __future__ import annotations

import subprocess
import sys

import pytest
import tgzr.orgs.modules.boosts.server as boosts_server
import tgzr.orgs.modules.points.server as points_server
import tgzr.orgs.modules.points_client.server as client_server
import tgzr.orgs.modules.status.server as status_server
import tgzr.orgs.modules.talky.server as talky_server
import tgzr.orgs.modules.wishes.server as wishes_server
from org_conftest import *  # noqa: F403 - the org fixtures (issuer...)
from org_conftest import ISSUER, add_member
from xorg_helpers import link, settle, start_org, user_subject, wait_until

STUDIO = [status_server.module, talky_server.module, client_server.module, wishes_server.module]
BANK = [points_server.module, boosts_server.module]


@pytest.fixture
def world(tmp_path, issuer):
    """A studio with a wishlist, a points org, and another org with points of its own."""
    started = {}
    # The studio last: the access index's model is per process, the last org started sets it.
    for name, modules in (("bank", BANK), ("rogue", BANK), ("studio", STUDIO)):
        live = started[name] = start_org(tmp_path, issuer, name, modules)
        live.org.seed_entity_types()
        live.org.seed_access()
        if modules is BANK:
            assert live.command("org.Membership.set_policy", {"open": True, "groups": []}).status_code == 200
    studio = started["studio"]
    for sub in ("ada", "ben"):
        add_member(studio.org, sub, "member")
    link(studio, started["bank"], connections=["points_client"], accept={"connections": [{"for_app": "points_client"}]})
    link(studio, started["rogue"], accept={})
    settle(*started.values())
    yield started
    for live in reversed(list(started.values())):
        live.stop()


def ask(live, name, params=None, sub="ada"):
    r = live.query(name, params, sub=sub)
    assert r.status_code == 200, r.text
    return r.json()["result"]


def run(live, name, payload=None, aggregate_id=None, sub="ada"):
    r = live.command(name, payload, aggregate_id, sub=sub)
    assert r.status_code == 200, r.text
    settle(live)
    return r.json()["aggregate_id"]


def refused(live, name, payload=None, aggregate_id=None, sub="ada"):
    r = live.command(name, payload, aggregate_id, sub=sub)
    assert r.status_code >= 400, r.text
    return r.json()


def choose(studio, bank) -> None:
    run(
        studio,
        "settings.Value.set",
        {"entity_id": None, "key": "points_client.points_org", "values": {"url": bank.url}},
        sub=studio.admin,
    )


def group_of(studio) -> str:
    """The org's group of wishlists, created with the first one."""
    groups = ask(studio, "wishes.wishlists", sub=studio.admin)["groups"]
    group = {"type": "wishlists", "code": "wishlists", "name": "Wishlists"}
    return groups[0]["id"] if groups else run(studio, "entities.Entity.create", group, sub=studio.admin)


def open_list(studio, title="Our wishes", relation="contributor", subject="org:self#member") -> str:
    """As the app does: an entity, and who may write in it."""
    code = title.lower().replace(" ", "-")
    entity = {"type": "wishlist", "code": code, "name": title, "parent_id": group_of(studio)}
    found = run(studio, "entities.Entity.create", entity, sub=studio.admin)
    run(
        studio,
        "access.Tuple.grant",
        {"object": f"entity:{found}", "relation": relation, "subject": subject},
        sub=studio.admin,
    )
    return found


def lists(studio, sub="ada") -> dict:
    return {w["title"]: w for w in ask(studio, "wishes.wishlists", sub=sub)["lists"]}


def wish(studio, title="A QR code app", sub="ada", accept=True, wishlist=None) -> str:
    wishlist = wishlist or lists(studio, sub)["Our wishes"]["id"]
    wid = run(studio, "wishes.Wish.propose", {"wishlist": wishlist, "title": title, "body": "Please"}, sub=sub)
    wait_until(lambda: ask(studio, "wishes.get", {"id": wid}, sub=sub)["entity_id"], what="the wish's entity")
    settle(studio)
    if accept:
        give(studio, wid, "accepted")
    return wid


def give(studio, wid, status, reason="", sub=None) -> None:
    """A moderator's status, once the wish has it."""
    who = sub or studio.admin
    run(studio, "wishes.Wish.set_status", {"status": status, "reason": reason}, wid, sub=who)
    wait_until(lambda: ask(studio, "wishes.get", {"id": wid}, sub=who)["status"] == status, what=status)
    settle(studio)


def trust(bank, amount, sub="ada") -> None:
    run(
        bank,
        "points.Wallet.grant",
        {"kind": "trust", "amount": amount, "to": f"{ISSUER}|{sub}"},
        sub=bank.admin,
    )


def pay(bank, studio, vote, amount, sub="ada", **kw) -> str:
    body = {"kind": "trust", "amount": amount, "org": studio.url, "app": "wishes", "reference": vote, **kw}
    run(bank, "points.Wallet.spend", body, sub=sub)
    return ask(bank, "points.receipt", {"org": body["org"], "reference": vote}, sub=sub)["token"]


def upvote(studio, bank, wid, amount, sub="ada") -> str:
    vote = run(studio, "wishes.Vote.prepare", {"wish_id": wid, "amount": amount}, sub=sub)
    run(studio, "wishes.Vote.confirm", {"receipt": pay(bank, studio, vote, amount, sub)}, vote, sub=sub)
    return vote


def test_choosing_the_points_org(world):
    studio, bank = world["studio"], world["bank"]
    found = ask(studio, "points_client.status")
    assert found["state"] == "not_chosen" and "admin" in found["message"]
    assert {c["url"] for c in ask(studio, "points_client.candidates")} == {bank.url, world["rogue"].url}
    key = {"entity_id": None, "key": "points_client.points_org"}
    for url, why in (("https://nowhere.test", "not linked"), (studio.url, "no 'points' module")):
        body = refused(studio, "settings.Value.set", {**key, "values": {"url": url}}, sub=studio.admin)
        assert why in body["detail"]
    refused(studio, "settings.Value.set", {**key, "values": {"url": bank.url}})  # admins only
    choose(studio, bank)
    assert ask(studio, "points_client.status") == {
        "state": "ready", "message": "", "url": bank.url, "name": "bank", "here": False, "org_url": studio.url,
    }  # fmt: skip
    # Its own points org: possible for an org that has both.
    assert ask(studio, "points_client.people", {"members": []}) == {}
    [ada] = [m["id"].removeprefix("member:") for m in ask(studio, "org.lookup", {"text": "ada", "kinds": ["member"]})]
    actor = ask(studio, "points_client.people", {"members": [ada]})[ada]
    found = ask(studio, "points_client.members", {"actors": [actor, "https://elsewhere|x"]})
    assert list(found) == [actor] and found[actor]["member"] == ada


def test_a_points_org_that_is_gone(world):
    studio, bank = world["studio"], world["bank"]
    choose(studio, bank)
    [lid] = [r.id for r in studio.org.link_book.all() if r.peer_url == bank.url]
    peers = studio.org.peers
    peers._modules.clear()
    bank.server.should_exit = True
    bank.thread.join(timeout=10)
    assert ask(studio, "points_client.status")["state"] == "unreachable"
    assert studio.post(f"/links/{lid}/revoke", {"reason": "x"}).status_code == 200
    wait_until(lambda: ask(studio, "points_client.status")["state"] == "unavailable", what="the link's end")


def test_a_wish_from_idea_to_done(world):
    studio, bank = world["studio"], world["bank"]
    assert ask(studio, "wishes.wishlists") == {"lists": [], "groups": [], "can_create": False}
    assert ask(studio, "wishes.wishlists", sub=studio.admin)["can_create"]
    refused(studio, "entities.Entity.create", {"type": "wishlist", "code": "mine"})  # not an admin
    root = open_list(studio)
    early = {"wishlist": "nowhere", "title": "Too early", "body": ""}
    assert refused(studio, "wishes.Wish.propose", early, sub=studio.admin)["reason"] == "no_wishlist"
    choose(studio, bank)

    wid = wish(studio, "Weather / météo", accept=False)
    row = ask(studio, "wishes.get", {"id": wid})
    assert (row["status"], row["can_vote"], row["mine"], row["can_edit"]) == ("proposed", False, True, True)
    assert (row["status_label"], row["waiting"], row["wishlist_title"]) == ("Proposed", True, "Our wishes")
    # Not accepted: no votes.
    body = refused(studio, "wishes.Vote.prepare", {"wish_id": wid, "amount": 10})
    assert body["reason"] == "voting_closed" and "accepted" in body["detail"]
    # Its author edits it, someone else does not.
    run(studio, "wishes.Wish.edit", {"title": "Weather app", "body": "With rain"}, wid)
    refused(studio, "wishes.Wish.edit", {"title": "Mine now", "body": ""}, wid, sub="ben")
    refused(studio, "wishes.Wish.set_status", {"status": "accepted"}, wid)
    give(studio, wid, "accepted")
    refused(studio, "wishes.Wish.edit", {"title": "Something else", "body": ""}, wid)  # people upvote what they read

    # Upvoted by two people, twice by one.
    trust(bank, 50), trust(bank, 30, "ben")
    assert "at least 10" in refused(studio, "wishes.Vote.prepare", {"wish_id": wid, "amount": 9})["detail"]
    upvote(studio, bank, wid, 20), upvote(studio, bank, wid, 30), upvote(studio, bank, wid, 15, "ben")
    row = ask(studio, "wishes.get", {"id": wid})
    assert (row["trust"], row["people"], row["my_trust"]) == (65, 2, 50)
    assert ask(bank, "points.wallet")["balances"]["trust"]["amount"] == 0
    # Who trusted it, the latest first; each person once in the row's names.
    page = ask(studio, "wishes.votes", {"wish_id": wid, "limit": 2}, sub="ben")
    assert [v["amount"] for v in page["votes"]] == [15, 30] and page["more"]
    assert [v["amount"] for v in ask(studio, "wishes.votes", {"wish_id": wid, "skip": 2})["votes"]] == [20]
    names = [v["name"] for v in page["votes"]]
    assert all(names) and row["supporters"] == names
    # A payment's reference tells its owner what it was for.
    mine = [m["reference"] for m in ask(bank, "points.history")["moves"] if m["what"] == "spent"]
    assert ask(studio, "wishes.voted", {"votes": mine}) == dict.fromkeys(mine, {"wish_id": wid, "title": "Weather app"})
    assert ask(studio, "wishes.voted", {"votes": mine}, sub="ben") == {}
    give(studio, wid, "in_progress")
    assert ask(studio, "wishes.get", {"id": wid})["can_vote"]  # until it is over

    # Its conversation is Talky's, on its entity, for those who may write in the wishlist.
    run(studio, "talky.Message.post", {"entity_id": row["entity_id"], "body": "Snow too?"}, sub="ben")
    [msg] = ask(studio, "talky.timeline", {"entity_id": row["entity_id"]})
    assert msg["body"] == "Snow too?"
    info = ask(studio, "talky.conversation_for", {"entity_id": row["entity_id"]})
    assert (info["entity_type"], info["entity_icon"]) == ("Wish", "star")
    [talk] = ask(studio, "talky.conversations", sub="ben")
    assert (talk["entity_name"], talk["entity_type"], talk["entity_icon"]) == ("Weather app", "Wish", "star")
    [named] = [e for e in ask(studio, "entities.children", {"parent_id": root}) if e["id"] == row["entity_id"]]
    assert (named["name"], named["code"]) == ("Weather app", f"weather-app-{wid[:4]}")  # both follow the title

    assert named["status"] == "in_progress"  # and the status is the entity's
    give(studio, wid, "done")
    assert refused(studio, "wishes.Vote.prepare", {"wish_id": wid, "amount": 10})["reason"] == "voting_closed"
    assert "why" in refused(studio, "wishes.Wish.set_status", {"status": "declined"}, wid, sub=studio.admin)["detail"]


def test_the_status_is_the_entitys_and_each_list_may_have_its_own(world):
    studio, bank = world["studio"], world["bank"]
    first, second = open_list(studio), open_list(studio, "Tools")
    choose(studio, bank)
    wid = wish(studio)
    entity = ask(studio, "wishes.get", {"id": wid})["entity_id"]

    def on_entity(status):
        run(studio, "entities.Entity.change_status", {"status": status}, entity, sub=studio.admin)
        wait_until(lambda: ask(studio, "wishes.get", {"id": wid})["status"] == status, what=status)

    [choices] = ask(studio, "status.choices", {"entity_ids": [entity]})
    assert choices["scheme"] == "wishes" and len(choices["statuses"]) == 6
    # Changed in another app: the wish follows, without the reason of the status it had.
    give(studio, wid, "declined", "Not now")
    assert ask(studio, "wishes.get", {"id": wid})["reason"] == "Not now"
    on_entity("planned")
    row = ask(studio, "wishes.get", {"id": wid})
    assert (row["reason"], row["can_vote"], row["status_label"]) == ("", True, "Planned")
    assert "not a status" in refused(
        studio, "entities.Entity.change_status", {"status": "someday"}, entity, sub=studio.admin
    )["detail"]  # fmt: skip
    give(studio, wid, "accepted", "Good idea")  # the reason of a new one, then another reason for the same
    run(studio, "wishes.Wish.set_status", {"status": "accepted", "reason": "Great"}, wid, sub=studio.admin)
    wait_until(lambda: ask(studio, "wishes.get", {"id": wid})["reason"] == "Great", what="the new reason")

    # Another wishlist with other statuses, and other rules: its settings.
    def configure(key, values, at=second):
        run(studio, "settings.Value.set", {"entity_id": at, "key": key, "values": values}, sub=studio.admin)

    configure("status.scheme", {"by_type": {"wish": "basic"}})
    configure("wishes.rules", {"min_vote": 50, "voting": ["todo"]})
    refused(
        studio,
        "settings.Value.set",
        {"entity_id": second, "key": "points_client.points_org", "values": {"url": bank.url}},
        sub=studio.admin,
    )  # the whole org has one points org
    found = lists(studio)
    assert [s["code"] for s in found["Tools"]["statuses"]] == ["todo", "in_progress", "done", "cancel"]
    assert [s["code"] for s in found["Tools"]["statuses"] if s["votes"]] == ["todo"]
    assert (found["Tools"]["min_vote"], found["Our wishes"]["min_vote"]) == (50, 10)
    tool = wish(studio, "A better hammer", accept=False, wishlist=second)
    row = ask(studio, "wishes.get", {"id": tool})
    assert (row["status"], row["can_vote"], row["wishlist"], row["wishlist_title"]) == ("todo", True, second, "Tools")
    assert "at least 50" in refused(studio, "wishes.Vote.prepare", {"wish_id": tool, "amount": 10})["detail"]
    body = refused(studio, "wishes.Wish.set_status", {"status": "accepted"}, tool, sub=studio.admin)
    assert "expected one of: todo" in body["detail"]
    assert "why" in refused(studio, "wishes.Wish.set_status", {"status": "cancel"}, tool, sub=studio.admin)["detail"]

    def titles(**params):
        return [(r["title"], r["wishlist_title"]) for r in ask(studio, "wishes.list", params)]

    assert titles(sort="new") == [("A better hammer", "Tools"), ("A QR code app", "Our wishes")]
    assert titles(wishlist=second) == [("A better hammer", "Tools")]
    assert titles(show="waiting") == [("A better hammer", "Tools")]
    give(studio, tool, "done")
    assert titles(show="open") == [("A QR code app", "Our wishes")]
    # Merging stays in a list; a wish moves to another one like any entity.
    assert "another wishlist" in refused(studio, "wishes.Wish.merge", {"into": wid}, tool, sub=studio.admin)["detail"]
    run(studio, "entities.Entity.move", {"parent_id": first}, row["entity_id"], sub=studio.admin)
    assert ask(studio, "wishes.get", {"id": tool})["wishlist_title"] == "Our wishes"
    run(studio, "entities.Entity.archive", {}, entity, sub=studio.admin)
    assert ("A QR code app", "Our wishes") not in titles()
    assert refused(studio, "wishes.Vote.prepare", {"wish_id": wid, "amount": 10})["reason"] == "voting_closed"


def test_a_list_for_some_with_its_own_moderators(world):
    studio, bank = world["studio"], world["bank"]
    choose(studio, bank)
    open_list(studio)
    private = open_list(studio, "The team", subject=user_subject("ben"), relation="editor")
    assert set(lists(studio)) == {"Our wishes"} and set(lists(studio, "ben")) == {"Our wishes", "The team"}
    found = lists(studio, "ben")
    assert found["The team"]["moderator"] and not found["Our wishes"]["moderator"]
    refused(studio, "wishes.Wish.propose", {"wishlist": private, "title": "Let me in", "body": ""})
    wid = wish(studio, "A quiet room", "ben", accept=False, wishlist=private)
    assert ask(studio, "org.attention", sub="ben")["by_module"]["wishes"] == 1
    for query, params in (("wishes.get", {"id": wid}), ("wishes.votes", {"wish_id": wid})):
        assert studio.query(query, params, sub="ada").status_code == 404
    assert ask(studio, "wishes.list") == [] and len(ask(studio, "wishes.list", {"moderated": True}, sub="ben")) == 1
    give(studio, wid, "accepted", sub="ben")
    assert "does not exist" in refused(studio, "wishes.Vote.prepare", {"wish_id": wid, "amount": 10})["detail"]
    public = wish(studio, "A louder one", accept=False)
    refused(studio, "wishes.Wish.set_status", {"status": "accepted"}, public, sub="ben")
    # A wish entity made by hand is nobody's wish: the rest goes on.
    made = {"type": "wish", "code": "by-hand", "parent_id": private}
    by_hand = run(studio, "entities.Entity.create", made, sub="ben")
    run(studio, "entities.Entity.change_status", {"status": "done"}, by_hand, sub="ben")
    give(studio, wid, "planned", sub="ben")
    assert [w["title"] for w in ask(studio, "wishes.list", {"wishlist": private}, sub="ben")] == ["A quiet room"]


def test_the_group_of_wishlists_goes_for_all_of_them(world):
    studio, bank = world["studio"], world["bank"]
    choose(studio, bank)
    top = {"type": "wishlist", "code": "alone"}
    assert "top level" in refused(studio, "entities.Entity.create", top, sub=studio.admin)["detail"]
    first, group = open_list(studio), group_of(studio)
    assert ask(studio, "wishes.wishlists", sub=studio.admin)["groups"] == [
        {"id": group, "title": "Wishlists", "can_share": True}
    ]

    def grant_group(relation, sub):
        payload = {"object": f"entity:{group}", "relation": relation, "subject": user_subject(sub)}
        run(studio, "access.Tuple.grant", payload, sub=studio.admin)

    # An editor of the group, who is no org admin, creates lists and moderates them all.
    assert not ask(studio, "wishes.wishlists", sub="ben")["can_create"]
    grant_group("editor", "ben")
    seen = ask(studio, "wishes.wishlists", sub="ben")
    assert seen["can_create"] and [(g["id"], g["can_share"]) for g in seen["groups"]] == [(group, False)]
    private = run(
        studio,
        "entities.Entity.create",
        {"type": "wishlist", "code": "team", "name": "The team", "parent_id": group},
        sub="ben",
    )
    assert {w["title"]: w["moderator"] for w in lists(studio, "ben").values()} == {"Our wishes": True, "The team": True}
    assert set(lists(studio)) == {"Our wishes"}  # the group gives nothing to the others

    # Its settings are those of its lists, unless one has its own.
    def rules(at, values):
        payload = {"entity_id": at, "key": "wishes.rules", "values": values}
        run(studio, "settings.Value.set", payload, sub=studio.admin)

    rules(group, {"min_vote": 30})
    rules(private, {"min_vote": 50})
    scheme = {"entity_id": group, "key": "status.scheme", "values": {"by_type": {"wish": "basic"}}}
    run(studio, "settings.Value.set", scheme, sub=studio.admin)
    found = lists(studio, "ben")
    assert (found["Our wishes"]["min_vote"], found["The team"]["min_vote"]) == (30, 50)
    assert found["Our wishes"]["statuses"][0]["code"] == "todo"

    # Archiving a list, or the group, hides its wishes and stops the upvotes.
    rules(first, {"voting": ["todo"]})
    wid = wish(studio, accept=False, wishlist=first)
    vote = {"wish_id": wid, "amount": 30}
    run(studio, "wishes.Vote.prepare", vote)
    for archived in (first, group):
        run(studio, "entities.Entity.archive", {}, archived, sub=studio.admin)
        assert ask(studio, "wishes.list") == [] and lists(studio) == {}
        assert refused(studio, "wishes.Vote.prepare", vote)["reason"] == "voting_closed"
        more = {"wishlist": first, "title": "One more", "body": ""}
        assert refused(studio, "wishes.Wish.propose", more)["reason"] == "no_wishlist"
        run(studio, "entities.Entity.restore", {}, archived, sub=studio.admin)
    assert len(ask(studio, "wishes.list")) == 1


def test_entity_codes():
    code = wishes_server._entity_code
    assert code("Météo / l'été", "61e21f96") == "meteo-l-ete-61e2"
    assert code("日本語", "61e21f96") == "wish-61e2" and len(code("a word " * 20, "61e21f96")) <= 45


def test_what_a_vote_refuses(world):
    studio, bank, rogue = world["studio"], world["bank"], world["rogue"]
    open_list(studio), choose(studio, bank)
    wid = wish(studio)
    trust(bank, 100), trust(bank, 100, "ben"), trust(rogue, 100)
    vote = run(studio, "wishes.Vote.prepare", {"wish_id": wid, "amount": 20})
    assert [v["id"] for v in ask(studio, "wishes.pending_votes")] == [vote]
    assert ask(studio, "wishes.pending_votes", sub="ben") == []

    def confirm(token, sub="ada"):
        return refused(studio, "wishes.Vote.confirm", {"receipt": token}, vote, sub=sub)

    # Another points org's receipt, linked or not chosen; someone else's; another amount's.
    assert confirm(pay(rogue, studio, vote, 20))["reason"] == "invalid_statement"
    assert confirm(pay(bank, studio, vote, 20, "ben"))["reason"] == "bad_receipt"
    assert confirm(pay(bank, studio, "vote-other", 20))["reason"] == "bad_receipt"
    assert confirm(pay(bank, studio, vote, 20, org=rogue.url))["reason"] == "invalid_statement"  # paid elsewhere
    assert confirm("nonsense")["reason"] == "invalid_statement"
    other = run(studio, "wishes.Vote.prepare", {"wish_id": wid, "amount": 10})
    assert refused(
        studio, "wishes.Vote.confirm", {"receipt": pay(bank, studio, other, 20)}, other
    )["reason"] == "bad_receipt"  # fmt: skip
    assert ask(studio, "wishes.get", {"id": wid})["trust"] == 0

    token = pay(bank, studio, vote, 20)
    assert refused(studio, "wishes.Vote.confirm", {"receipt": token}, vote, sub="ben")["status"] == 404
    run(studio, "wishes.Vote.confirm", {"receipt": token}, vote)
    run(studio, "wishes.Vote.confirm", {"receipt": token}, vote)  # again: counted once
    assert ask(studio, "wishes.get", {"id": wid})["trust"] == 20


def test_a_paid_vote_counts_whatever_happens_next(world):
    studio, bank = world["studio"], world["bank"]
    open_list(studio), choose(studio, bank)
    kept, double = wish(studio, "Date poll"), wish(studio, "Doodle", "ben")
    trust(bank, 100)
    upvote(studio, bank, double, 10)
    late = run(studio, "wishes.Vote.prepare", {"wish_id": double, "amount": 20})
    token = pay(bank, studio, late, 20)
    # Merged between the payment and the confirmation, and cancelled by mistake.
    refused(studio, "wishes.Wish.merge", {"into": kept}, double)
    assert "itself" in refused(studio, "wishes.Wish.merge", {"into": double}, double, sub=studio.admin)["detail"]
    run(studio, "wishes.Wish.merge", {"into": kept}, double, sub=studio.admin)
    run(studio, "wishes.Vote.cancel", {}, late)
    assert ask(studio, "wishes.pending_votes") == []
    run(studio, "wishes.Vote.confirm", {"receipt": token}, late)
    assert [(r["title"], r["trust"]) for r in ask(studio, "wishes.list")] == [("Date poll", 30)]
    row = ask(studio, "wishes.get", {"id": double})
    assert row["merged_into"] == kept and not row["can_vote"]
    assert refused(studio, "wishes.Vote.prepare", {"wish_id": double, "amount": 10})["reason"] == "voting_closed"
    assert "duplicate" in refused(studio, "wishes.Wish.merge", {"into": double}, kept, sub=studio.admin)["detail"]


def test_moderators_and_lists(world):
    studio, bank = world["studio"], world["bank"]
    open_list(studio), choose(studio, bank)
    first = wish(studio, "QR codes", accept=False)
    second = wish(studio, "Bill split", "ben", accept=False)
    board = lambda: lists(studio, "ben")["Our wishes"]  # noqa: E731
    assert not board()["moderator"]
    studio.run(
        "access.Tuple", "grant", {"object": "org:self", "relation": "wishes:moderator", "subject": user_subject("ben")}
    )
    settle(studio)
    wait_until(lambda: board()["moderator"], what="ben as a moderator")
    assert board()["waiting"] == 2 and not ask(studio, "wishes.wishlists", sub="ben")["can_create"]
    asked = ask(studio, "org.attention", sub="ben")
    assert asked["by_module"]["wishes"] == 2
    assert asked["details"]["wishes"] == {
        "count": 2, "text": "2 new wishes to accept or decline", "page": "/moderation"
    }  # fmt: skip
    assert ask(studio, "org.attention")["by_module"]["wishes"] == 0
    give(studio, first, "accepted", sub="ben")
    trust(bank, 10), upvote(studio, bank, first, 10)

    def titles(**params):
        return [r["title"] for r in ask(studio, "wishes.list", params)]

    assert titles() == ["QR codes", "Bill split"]
    assert titles(sort="new") == ["Bill split", "QR codes"]
    assert titles(statuses=["proposed"]) == ["Bill split"]
    assert titles(mine=True) == ["QR codes"]
    assert titles(search="PLEASE split") == ["Bill split"] and titles(search="100%") == []
    assert ask(studio, "wishes.get", {"id": second})["author_name"]


@pytest.mark.parametrize("name", ["points_client", "wishes"])
def test_contracts_import_without_the_org(name):
    code = f"import sys, tgzr.orgs.modules.{name}.contract; assert 'tgzr.orgs.org' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], check=True)
