"""D52: the directory module links org members to people."""

from __future__ import annotations

from org_conftest import add_member, bearer
from tgzr.orgs.org.auth import system_principal
from tgzr.orgs.org.modules.context import ReactionCtx

ADMIN = system_principal("test")


def people(client, issuer):
    return client.get("/queries/directory/people", headers=bearer(issuer.token())).json()


def by_member(org, member_id):
    return [e for e in org.store.read(after=0, limit=1000) if e.data.get("member_id") == member_id]


def test_a_new_member_becomes_a_person(client, org, issuer):
    org.catch_up()
    alice = org.member_book.by_identity("https://issuer.test", "alice").id
    bob = add_member(org, "bob", "member")
    org.catch_up()
    rows = {p["member_id"]: p for p in people(client, issuer)}
    assert rows[alice]["email"] == "alice@test.example" and rows[alice]["name"] == "alice"
    assert rows[bob]["email"] == "bob@test.example"
    (registered,) = [e for e in by_member(org, bob) if e.event_type == "directory.Person.Registered"]
    assert registered.actor == "org|reaction:directory.register_member"


def test_an_existing_person_with_the_same_email_is_linked(client, org, issuer):
    pid = org.commands.execute(
        ADMIN, "directory.Person", "register", {"name": "Robert", "email": "Bob@Test.Example"}
    ).aggregate_id
    org.catch_up()
    bob = add_member(org, "bob", "member")
    org.catch_up()
    rows = [p for p in people(client, issuer) if p["email"].lower() == "bob@test.example"]
    assert [(p["id"], p["name"], p["member_id"]) for p in rows] == [(pid, "Robert", bob)]
    assert [e.event_type for e in by_member(org, bob) if e.module == "directory"] == ["directory.Person.LinkedToMember"]


def test_replaying_the_reaction_duplicates_nothing(client, org, issuer):
    add_member(org, "bob", "member")
    org.catch_up()
    before = len(people(client, issuer))
    runner = next(r for n, r in org.reactions.runners.items() if n.endswith("register_member"))
    # The store refuses to move tracking back: run the handler again by hand.
    for ev in org.store.read(after=0, limit=1000):
        if ev.event_type == "org.Member.Activated":
            ctx = ReactionCtx(org.commands.module_context("directory"), runner.follower.principal, ev)
            runner.follower.spec.handler(ctx, ev)
            assert ctx._pending == []
    assert len(people(client, issuer)) == before
