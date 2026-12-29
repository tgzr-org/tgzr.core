"""D52: org membership. Invitations by email, first sign-in with a verified
email, (issuer, subject) binding, suspension, removal, bootstrap admin; groups on
invitations and the join policy (V3-D84)."""

from __future__ import annotations

import logging
import threading

import pytest
from fastapi.testclient import TestClient
from org_conftest import ISSUER, add_member, bearer, grant, make_org_settings, post_path, sync_access, sync_members
from tgzr.orgs.org.api.app import create_app
from tgzr.orgs.org.auth import NotAMember, system_principal
from tgzr.orgs.org.members import EMAILS, MEMBERS_ACTOR
from tgzr.orgs.org.modules import CommandRejected
from tgzr.orgs.org.org import Org

SYSTEM = system_principal("test")
INVITE = "/aggregates/org.Member/commands/invite"


def cmd(path_or_id: str, command: str | None = None) -> str:
    return f"/aggregates/org.Member/{path_or_id}/commands/{command}" if command else path_or_id


def invite(client, issuer, email, *groups, sub="alice"):
    r = post_path(client, INVITE, json={"email": email, "groups": list(groups)}, headers=bearer(issuer.token(sub=sub)))
    return r


def me(client, token):
    return client.get("/me", headers=bearer(token))


def events(org, topic):
    return [e for e in org.store.read(after=0, limit=1000) if e.event_type == topic]


def test_invite_then_first_sign_in_activates(client, org, issuer):
    r = invite(client, issuer, "Bob@Test.Example", "reader")
    assert r.status_code == 200, r.text
    bob = issuer.token(sub="bob")  # email bob@test.example, verified
    got = me(client, bob)
    assert got.status_code == 200, got.text
    # The activation wrote group:reader#member@user:...|bob and waited for the access
    # index: the first request already sees the group.
    got = got.json()
    assert "roles" not in got
    assert got["groups"] == ["reader"] and got["relations"] == ["member"]
    assert {"directory:read", "entities:read", "tasks:read"} <= set(got["permissions"])
    assert "tasks:write" not in got["permissions"]
    (act,) = events(org, "org.Member.Activated")[1:]  # [0] is alice's
    assert act.data == {"issuer": ISSUER, "subject": "bob", "name": "bob@test.example", "email": "bob@test.example"}
    assert act.actor == f"org|{MEMBERS_ACTOR}"
    # Later requests find the member by (issuer, subject): no second activation.
    sync_members(org)
    assert me(client, issuer.token(sub="bob", extra={"email": None})).status_code == 200
    assert len(events(org, "org.Member.Activated")) == 2


@pytest.mark.parametrize("verified", [False, "false"])  # missing: asked from UserInfo
def test_unverified_email_is_refused(client, issuer, verified):
    invite(client, issuer, "bob@test.example", "reader")
    r = me(client, issuer.token(sub="bob", extra={"email_verified": verified, "jti": "x"}))
    assert (
        r.status_code == 403 and r.json()["detail"] == "email bob@test.example is not verified by the identity provider"
    )


def test_verified_as_a_string_is_accepted(client, issuer):
    invite(client, issuer, "bob@test.example", "reader")
    assert me(client, issuer.token(sub="bob", extra={"email_verified": "true"})).status_code == 200


def test_unknown_user_and_missing_email(client, issuer):
    r = me(client, issuer.token(sub="eve"))
    assert r.status_code == 403
    assert (
        r.json()["detail"]
        == "eve@test.example is not a member of this org: ask an org admin to invite eve@test.example"
    )
    r = me(client, issuer.token(sub="eve", extra={"email": None, "email_verified": False}))
    # No email in the token: UserInfo (not configured here) is asked, and fails closed.
    assert r.status_code == 401


def test_suspend_reactivate_remove_and_invite_again(client, org, issuer):
    mid = add_member(org, "bob")
    admin = bearer(issuer.token())
    bob = issuer.token(sub="bob")
    assert me(client, bob).status_code == 200
    assert post_path(client, cmd(mid, "suspend"), json={}, headers=admin).status_code == 200
    sync_members(org)
    r = me(client, bob)
    assert r.status_code == 403 and r.json()["detail"] == "membership suspended"
    assert post_path(client, cmd(mid, "reactivate"), json={}, headers=admin).status_code == 200
    sync_members(org)
    assert me(client, bob).status_code == 200
    assert post_path(client, cmd(mid, "remove"), json={}, headers=admin).status_code == 200
    sync_members(org)
    r = me(client, bob)
    assert r.status_code == 403 and "not a member" in r.json()["detail"]
    r = post_path(client, cmd(mid, "suspend"), json={}, headers=admin)
    assert r.status_code == 400 and "removed" in r.json()["detail"]
    # Invited again: a new membership, bound at the next sign-in.
    r = invite(client, issuer, "bob@test.example", "reader")
    assert r.status_code == 200 and r.json()["aggregate_id"] != mid
    sync_members(org)
    got = me(client, issuer.token(sub="bob", extra={"jti": "again"}))
    assert got.status_code == 200 and got.json()["groups"] == ["reader"]
    sync_members(org)
    rows = client.get("/queries/org/members", params={"include_removed": True}, headers=admin).json()
    assert sorted((m["email"], m["state"]) for m in rows) == [
        ("alice@test.example", "active"),
        ("bob@test.example", "active"),
    ]  # the removed row gave way to the new invitation


def test_invitation_rules(client, org, issuer):
    assert invite(client, issuer, "bob@test.example", "reader").status_code == 200
    r = invite(client, issuer, "BOB@test.example", "member")
    assert r.status_code == 400 and "already a member" in r.json()["detail"]
    r = invite(client, issuer, "carol@test.example", "no pe")
    assert r.status_code == 400 and r.json()["detail"].startswith("invalid group id(s): no pe")
    r = invite(client, issuer, "not an email", "reader")
    assert r.status_code == 400 and "invalid email" in r.json()["detail"]
    # Only the org activates a membership.
    sync_members(org)
    mid = org.member_book.by_email("bob@test.example").id
    r = post_path(
        client,
        cmd(mid, "activate"),
        json={"issuer": ISSUER, "subject": "mallory", "name": "M", "email": "bob@test.example"},
        headers=bearer(issuer.token()),
    )
    assert r.status_code == 400 and "only the org" in r.json()["detail"]


def test_member_managers_cap_and_self_protection(client, org, issuer):
    """org:members_manager (V3-D84) invites and manages members, but only into groups whose
    memberships it may grant, never on an org admin, never on itself."""
    ma = add_member(org, "ma", "staff")
    grant(org, f"org:self#org:members_manager@user:{ISSUER}|ma")
    sync_access(org)
    h = bearer(issuer.token(sub="ma"))
    r = post_path(client, INVITE, json={"email": "x@test.example", "groups": ["admins"]}, headers=h)
    assert r.status_code == 400 and r.json()["detail"] == "you may not add members to: admins"
    r = post_path(client, INVITE, json={"email": "x@test.example", "groups": []}, headers=h)
    assert r.status_code == 200, r.text
    # Not on an org admin.
    alice = org.member_book.by_identity(ISSUER, "alice").id
    r = post_path(client, cmd(alice, "suspend"), json={}, headers=h)
    assert r.status_code == 400 and "org admin" in r.json()["detail"]
    # Never on yourself.
    r = post_path(client, cmd(ma, "remove"), json={}, headers=h)
    assert r.status_code == 400 and "your own membership" in r.json()["detail"]
    r = post_path(client, cmd(alice, "suspend"), json={}, headers=bearer(issuer.token()))
    assert r.status_code == 400 and "your own membership" in r.json()["detail"]
    # An admin invites into any group.
    assert invite(client, issuer, "y@test.example", "admins").status_code == 200
    # Without org:members:admin.
    add_member(org, "r", "readers")
    r = post_path(client, INVITE, json={"email": "z@test.example", "groups": []}, headers=bearer(issuer.token(sub="r")))
    assert r.status_code == 403


def test_bound_member_keeps_access_after_an_email_change(client, org, issuer):
    add_member(org, "bob", "reader")
    moved = issuer.token(sub="bob", extra={"email": "robert@elsewhere.example", "email_verified": False})
    got = me(client, moved)
    assert got.status_code == 200 and got.json()["groups"] == ["reader"]
    # Someone else showing bob's invited email does not get bob's membership.
    r = me(client, issuer.token(sub="impostor", extra={"email": "bob@test.example"}))
    assert r.status_code == 403


def test_concurrent_first_sign_ins_bind_once(client, org, issuer):
    invite(client, issuer, "bob@test.example", "reader")
    token = issuer.token(sub="bob")
    results: list[object] = []

    def sign_in():
        try:
            results.append(org.authenticator.authenticate(token).subject)
        except Exception as e:  # noqa: BLE001
            results.append(e)

    threads = [threading.Thread(target=sign_in) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == ["bob"] * 6, results
    assert len(events(org, "org.Member.Activated")) == 2  # alice's, and bob's once


def test_a_suspended_member_is_refused_with_the_reason(client, org, issuer):
    """The SSE stream's re-check is tested in test_stream.py."""
    mid = add_member(org, "bob", "member")
    bob = issuer.token(sub="bob")
    assert me(client, bob).status_code == 200
    org.commands.execute(SYSTEM, "org.Member", "suspend", {}, mid)
    sync_members(org)
    r = me(client, bob)
    assert r.status_code == 403 and r.json()["type"].endswith("/membership_required")
    assert r.json()["detail"] == "membership suspended"
    r = me(client, issuer.token(sub="eve"))
    assert r.status_code == 403 and r.json()["detail"].startswith("eve@test.example is not a member")


def test_bootstrap_admin_only_when_the_org_has_no_members(config, tmp_path, issuer, first_party_modules):
    settings = make_org_settings(config, tmp_path, admin_email="Boss@Test.Example")
    n = Org(settings, modules=first_party_modules, jwks_fetch=issuer.jwks)
    n.migrate()
    try:
        me_ = n.bootstrap_admin()
        assert me_
        assert n.bootstrap_admin() is None  # idempotent
        with TestClient(create_app(n)) as c:  # start: bootstrap again, nothing to do
            assert c.get("/me", headers=bearer(issuer.token(sub="boss"))).status_code == 200
            sync_access(n)  # the activation wrote group:admins#member@user:...|boss
            boss = c.get("/me", headers=bearer(issuer.token(sub="boss", extra={"jti": "2"}))).json()
            assert boss["groups"] == ["admins"] and "admin" in boss["relations"] and boss["permissions"] == ["*"]
        invited = events(n, "org.Member.Invited")
        assert [e.stream_id for e in invited] == [me_] and invited[0].data["email"] == "boss@test.example"
        # Every member removed: still "has members", no new admin (recovery is the CLI).
        n.commands.execute(SYSTEM, "org.Member", "remove", {}, me_)
        assert n.bootstrap_admin() is None
    finally:
        n.close()


def test_erasing_a_member(client, org, issuer):
    mid = add_member(org, "bob", "reader", email="bob@test.example")
    result = org.erase_subject(mid)
    assert "org.members" in result["rebuilt"]
    sync_members(org)
    rows = {m["id"]: m for m in client.get("/queries/org/members", headers=bearer(issuer.token())).json()}
    assert rows[mid]["email"] is None and rows[mid]["name"] is None and rows[mid]["state"] == "active"
    # Still the same (issuer, subject): erasure is not removal.
    assert me(client, issuer.token(sub="bob")).status_code == 200
    # The erased email no longer blocks an invitation.
    assert invite(client, issuer, "bob@test.example", "reader").status_code == 200


def test_cli_principal_cannot_activate(org):
    sync_members(org)
    alice = org.member_book.by_identity(ISSUER, "alice").id
    with pytest.raises(CommandRejected, match="only the org"):
        org.commands.execute(
            system_principal("cli"),
            "org.Member",
            "activate",
            {"issuer": ISSUER, "subject": "x", "name": "x", "email": "alice@test.example"},
            alice,
        )


def test_authenticator_without_membership_store(org_settings, issuer):
    from tgzr.orgs.org.auth import Authenticator

    auth = Authenticator(org_settings, jwks_fetch=issuer.jwks)
    with pytest.raises(NotAMember, match="no membership store"):
        auth.authenticate(issuer.token())


# -- profile refresh (name and verified email, at sign-in) -------------------------


def _row(org, mid):
    sync_members(org)
    [rec] = org.member_book.by_ids([mid])
    return rec.name, rec.email


def _fresh(org):
    """Forget when members were last refreshed (as if the interval elapsed)."""
    org.members._refreshed_at.clear()


def test_name_and_verified_email_follow_the_provider(client, org, issuer):
    bob = add_member(org, "bob", "reader")
    _fresh(org)
    tok = issuer.token(sub="bob", extra={"name": "Robert", "email": "Robert@New.Example"})
    assert me(client, tok).status_code == 200
    assert _row(org, bob) == ("Robert", "robert@new.example")
    (ev,) = events(org, "org.Member.ProfileRefreshed")
    assert ev.actor == f"org|{MEMBERS_ACTOR}" and ev.data == {"name": "Robert", "email": "robert@new.example"}
    # The identity is still (issuer, subject): another account with the old email gets nothing,
    # and the old email may be invited again.
    assert me(client, issuer.token(sub="mallory", extra={"email": "bob@test.example"})).status_code == 403
    assert invite(client, issuer, "bob@test.example", "reader").status_code == 200


def test_unchanged_profile_records_nothing(client, org, issuer):
    add_member(org, "bob", "reader")
    _fresh(org)
    assert me(client, issuer.token(sub="bob", extra={"name": "bob"})).status_code == 200
    assert events(org, "org.Member.ProfileRefreshed") == []


def test_unverified_email_keeps_the_stored_one(client, org, issuer):
    bob = add_member(org, "bob", "reader")
    _fresh(org)
    tok = issuer.token(sub="bob", extra={"name": "Robert", "email": "x@new.example", "email_verified": False})
    assert me(client, tok).status_code == 200
    assert _row(org, bob) == ("Robert", "bob@test.example")


def test_email_held_by_another_member_keeps_the_stored_one(client, org, issuer):
    bob = add_member(org, "bob", "reader")
    assert invite(client, issuer, "carol@test.example", "reader").status_code == 200
    _fresh(org)
    tok = issuer.token(sub="bob", extra={"name": "Robert", "email": "carol@test.example"})
    assert me(client, tok).status_code == 200  # never blocks the sign-in
    assert _row(org, bob) == ("Robert", "bob@test.example")
    # carol's invitation is untouched
    assert me(client, issuer.token(sub="carol")).status_code == 200


def test_refresh_is_throttled_and_can_be_turned_off(client, org, issuer):
    bob = add_member(org, "bob", "reader")
    _fresh(org)
    assert me(client, issuer.token(sub="bob")).status_code == 200  # refreshed now (unchanged)
    assert me(client, issuer.token(sub="bob", extra={"name": "Robert"})).status_code == 200
    assert _row(org, bob) == ("bob", "bob@test.example")  # within the interval
    org.members.refresh_every = 0
    _fresh(org)
    assert me(client, issuer.token(sub="bob", extra={"name": "Robert"})).status_code == 200
    assert _row(org, bob) == ("bob", "bob@test.example")  # turned off


def test_a_failing_profile_never_blocks_the_sign_in(org, issuer, caplog):
    bob = add_member(org, "bob", "reader")
    _fresh(org)

    def broken():
        raise RuntimeError("UserInfo unavailable")

    rec = org.member_book.by_identity(ISSUER, "bob")
    with caplog.at_level(logging.WARNING):
        assert org.members.check_member(ISSUER, "bob", broken) is None
    assert f"member {bob}: profile not refreshed: UserInfo unavailable" in caplog.text
    assert rec is not None


def test_only_the_org_refreshes_a_profile(client, org, issuer):
    bob = add_member(org, "bob", "reader")
    r = post_path(
        client,
        cmd(bob, "refresh_profile"),
        json={"name": "Evil", "email": "evil@x.example"},
        headers=bearer(issuer.token()),
    )
    assert r.status_code == 400 and "only the org refreshes" in r.text


# -- the display name, chosen by the member (V3-D89) --------------------------------------------


def names(org, *ids):
    return org.commands.module_context("org").member_names(ids)


def test_a_member_chooses_their_display_name(client, org, issuer):
    bob, alice = add_member(org, "bob", "reader"), org.member_book.by_identity(ISSUER, "alice").id
    tok = issuer.token(sub="bob", extra={"name": "bob"})

    def choose(name, member=bob):
        r = post_path(client, cmd(member, "set_display_name"), json={"name": name}, headers=bearer(tok))
        sync_members(org)
        return r

    assert choose("  Bob\nthe  Builder ").status_code == 200
    shown = me(client, tok).json()
    assert (shown["name"], shown["display_name"], shown["member"]) == ("Bob the Builder", "Bob the Builder", bob)
    assert names(org, bob) == {bob: "Bob the Builder"}
    found = client.get("/queries/org/lookup", params={"text": "builder"}, headers=bearer(issuer.token())).json()
    assert [r["id"] for r in found] == [f"member:{bob}"]
    rows = {m["id"]: m for m in client.get("/queries/org/members", headers=bearer(issuer.token())).json()}
    assert (rows[bob]["name"], rows[bob]["account_name"], rows[bob]["named"]) == ("Bob the Builder", "bob", True)
    # The sign-in's name changes behind it, and comes back when the choice is taken away.
    _fresh(org)
    me(client, issuer.token(sub="bob", extra={"name": "Robert"}))
    sync_members(org)
    assert names(org, bob) == {bob: "Bob the Builder"}
    assert org.member_book.by_ids([bob])[0].account_name == "Robert"
    _fresh(org)
    me(client, issuer.token(sub="bob", extra={"name": "Robert"}))
    assert len(events(org, "org.Member.ProfileRefreshed")) == 1  # nothing new: nothing recorded
    assert choose("").status_code == 200 and names(org, bob) == {bob: "Robert"}
    # Nobody else's, not even an admin's.
    assert choose("Alice in chains", member=alice).status_code == 400
    r = post_path(client, cmd(bob, "set_display_name"), json={"name": "Bobby"}, headers=bearer(issuer.token()))
    assert r.status_code == 400 and "themselves" in r.text
    # A rebuild gives the same names, and an erased member has none.
    choose("Builder")
    org.projections.get("org.members").rebuild()
    assert names(org, bob) == {bob: "Builder"}
    org.erase_subject(bob)
    sync_members(org)
    [rec] = org.member_book.by_ids([bob])
    assert (rec.name, rec.account_name, rec.email) == (None, None, None)


# -- the member book: one member at a time ---------------------------------------------------------


def test_the_book_reads_only_who_calls_and_only_again_when_they_change(client, org, issuer):
    from sqlalchemy import event as sa_event

    ids = {sub: add_member(org, sub, "reader") for sub in ("bob", "carol", "dave")}
    sync_members(org)
    book, reads = org.member_book, []

    def saw(_conn, _cursor, statement, params, *_):
        if "FROM org_members" in statement:
            reads.append(params)

    sa_event.listen(org.read_engine, "before_cursor_execute", saw)
    try:
        for _ in range(3):
            assert book.by_identity(ISSUER, "bob").id == ids["bob"]
            assert book.by_identity(ISSUER, "carol").id == ids["carol"]
        assert len(reads) == 2
        reads.clear()
        # Other things happen in the org, and to another member: nothing to read again.
        org.commands.execute(SYSTEM, "org.Member", "suspend", {}, ids["dave"])
        invite(client, issuer, "erin@test.example", "reader")
        sync_members(org)
        reads.clear()
        assert book.by_identity(ISSUER, "bob").state == "active" and reads == []
        org.commands.execute(SYSTEM, "org.Member", "suspend", {}, ids["bob"])
        sync_members(org)
        assert book.by_identity(ISSUER, "bob").state == "suspended" and len(reads) == 1
        assert book.by_identity(ISSUER, "carol").state == "active" and len(reads) == 1
    finally:
        sa_event.remove(org.read_engine, "before_cursor_execute", saw)
    assert book.by_identity(ISSUER, "nobody") is None and book.by_ids([]) == []


def test_the_book_keeps_who_it_knows_during_a_rebuild(org):
    from sqlalchemy import delete, update
    from tgzr.orgs.eventstore.schema import followers
    from tgzr.orgs.org.members import org_members

    add_member(org, "bob", "reader"), sync_members(org)
    book = org.member_book
    book.FRESH = 0.0  # read again each time
    assert book.by_identity(ISSUER, "bob") is not None
    org.followers.stop()
    with org.engine.begin() as conn:  # a rebuild that has just started
        conn.execute(update(followers).where(followers.c.name == "org.members").values(position=0))
        conn.execute(delete(org_members))
    book.refresh()
    assert book.by_identity(ISSUER, "bob").state == "active"


def test_who_holds_an_email_when_the_projection_is_behind(org):
    bob = add_member(org, "bob", "reader", email="bob@test.example")
    sync_members(org)
    book, read = org.member_book, org.store.read
    assert book.holder_of("Bob@Test.example", read) == bob
    org.followers.stop()
    org.commands.execute(SYSTEM, "org.Member", "remove", {}, bob)
    assert book.by_email("bob@test.example").state == "active"  # the table does not know yet
    assert book.holder_of("bob@test.example", read) is None
    again = org.commands.execute(SYSTEM, "org.Member", "invite", {"email": "bob@test.example", "groups": []})
    assert book.holder_of("bob@test.example", read) == again.aggregate_id


# -- open membership (V3-D38) -------------------------------------------------------------------

POLICY = "/aggregates/org.Membership/commands/set_policy"


def set_policy(client, issuer, sub="alice", **body):
    return post_path(client, POLICY, json=body, headers=bearer(issuer.token(sub=sub)))


def test_open_membership_is_off_by_default(client, issuer):
    r = me(client, issuer.token(sub="stranger"))
    assert r.status_code == 403 and "ask an org admin to invite" in r.json()["detail"]
    policy = client.get("/queries/org/membership_policy", headers=bearer(issuer.token())).json()
    assert policy == {"open": False, "groups": []}


def test_open_membership_lets_a_verified_person_join_in_the_policy_groups(client, org, issuer):
    assert set_policy(client, issuer, open=True, groups=["reader"]).status_code == 200
    r = me(client, issuer.token(sub="newcomer"))
    assert r.status_code == 200, r.text
    assert r.json()["groups"] == ["reader"]  # the first request sees the policy's groups
    # An ordinary member: invited and activated by the org, listed with the others.
    (inv,) = [e for e in events(org, "org.Member.Invited") if e.data["email"] == "newcomer@test.example"]
    assert inv.actor == f"org|{MEMBERS_ACTOR}" and inv.data["groups"] == ["reader"]
    sync_members(org)
    assert org.member_book.by_identity(ISSUER, "newcomer").state == "active"
    # An unverified email is still refused.
    r = me(client, issuer.token(sub="ghost", extra={"email_verified": False}))
    assert r.status_code == 403 and "not verified" in r.json()["detail"]


def test_open_membership_never_lets_a_removed_or_suspended_member_back(client, org, issuer):
    assert set_policy(client, issuer, open=True, groups=["reader"]).status_code == 200
    admin = bearer(issuer.token())
    gone, paused = add_member(org, "gone", "member"), add_member(org, "paused", "member")
    assert post_path(client, cmd(gone, "remove"), json={}, headers=admin).status_code == 200
    assert post_path(client, cmd(paused, "suspend"), json={}, headers=admin).status_code == 200
    sync_members(org)
    r = me(client, issuer.token(sub="gone"))
    assert r.status_code == 403 and "was removed from this org" in r.json()["detail"]
    r = me(client, issuer.token(sub="paused"))
    assert r.status_code == 403 and r.json()["detail"] == "membership suspended"
    # An admin can still invite the removed person again.
    assert invite(client, issuer, "gone@test.example", "reader").status_code == 200
    sync_members(org)
    assert me(client, issuer.token(sub="gone", extra={"jti": "again"})).status_code == 200


def test_open_membership_policy_rules(client, org, issuer):
    r = set_policy(client, issuer, open=True, groups=["no pe"])
    assert r.status_code == 400 and "invalid group id" in r.json()["detail"]
    # Only groups whose memberships the caller may grant (as for invitations).
    add_member(org, "ma", "staff")
    grant(org, f"org:self#org:members_manager@user:{ISSUER}|ma")
    sync_access(org)
    r = set_policy(client, issuer, sub="ma", open=True, groups=["admins"])
    assert r.status_code == 400 and "you may not add members to: admins" in r.json()["detail"]
    # Open with no group: people join as plain members (org:self#member@* in the default seed).
    assert set_policy(client, issuer, open=True, groups=[]).status_code == 200
    # Turned off again: strangers are refused.
    assert set_policy(client, issuer, open=False).status_code == 200
    assert me(client, issuer.token(sub="late")).status_code == 403


def test_a_removed_member_keeps_no_relation_when_invited_again(client, org, issuer):
    """V3-D84: removal revokes every tuple naming the person (group memberships included), so a
    members manager who invites a removed admin again cannot bring their admin rights back."""
    boss = add_member(org, "boss", "admin", email="boss@test.example")
    add_member(org, "ma", "staff")
    grant(org, f"org:self#org:members_manager@user:{ISSUER}|ma")
    sync_access(org)
    r = post_path(client, cmd(boss, "remove"), json={}, headers=bearer(issuer.token(sub="alice")))
    assert r.status_code == 200, r.text
    org.catch_up()  # the reaction revokes boss's tuples
    sync_members(org)
    sync_access(org)
    r = post_path(
        client, INVITE, json={"email": "boss@test.example", "groups": []}, headers=bearer(issuer.token(sub="ma"))
    )
    assert r.status_code == 200, r.text
    sync_members(org)
    claims = {"email": "boss@test.example", "email_verified": True, "name": "B"}
    got = me(client, issuer.token(sub="boss", extra=claims))
    assert got.status_code == 200, got.text
    sync_access(org)
    got = me(client, issuer.token(sub="boss", extra={**claims, "jti": "again"}))
    assert "admin" not in got.json()["relations"] and got.json()["groups"] == []


# -- one member per email, whatever happens at the same moment --------------------------------------


def _slow_look_up(org, monkeypatch, parties: int) -> None:
    """Everyone looks before anyone writes: the first ``parties`` look-ups wait for each other."""
    barrier, real, seen = threading.Barrier(parties), org.member_book.look_up, []

    def look_up(email, read_events):
        found = real(email, read_events)
        seen.append(email)
        if len(seen) <= parties:
            barrier.wait(10)
        return found

    monkeypatch.setattr(org.member_book, "look_up", look_up)


def _together(*calls) -> list[object]:
    results: list[object] = []

    def run(call):
        try:
            results.append(call())
        except Exception as e:  # noqa: BLE001
            results.append(e)

    threads = [threading.Thread(target=run, args=(c,)) for c in calls]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def test_first_requests_at_the_same_moment_make_one_member(client, org, issuer):
    assert set_policy(client, issuer, open=True, groups=["reader"]).status_code == 200
    for n in range(5):
        token = issuer.token(sub=f"new{n}")
        results = _together(*[lambda t=token: org.authenticator.authenticate(t).subject] * 6)
        assert results == [f"new{n}"] * 6, results
    invited = [e.data["email"] for e in events(org, "org.Member.Invited")]
    assert sorted(invited) == sorted(set(invited)) and len(invited) == 6  # alice, and five newcomers
    sync_members(org)
    assert org.followers.status()["org.members"]["status"] == "running"


def test_the_same_email_is_invited_once_when_everyone_looked_before_anyone_wrote(org, monkeypatch):
    _slow_look_up(org, monkeypatch, 3)
    body = {"email": "bob@test.example", "groups": []}
    results = _together(*[lambda: org.commands.execute(SYSTEM, "org.Member", "invite", dict(body))] * 3)
    refused = [r for r in results if isinstance(r, CommandRejected)]
    assert len(refused) == 2 and all("already a member" in str(r) for r in refused), results
    assert len([e for e in events(org, "org.Member.Invited") if e.data["email"] == "bob@test.example"]) == 1


def test_different_people_invited_at_the_same_moment_are_all_invited(org, monkeypatch):
    _slow_look_up(org, monkeypatch, 4)
    calls = [
        lambda n=n: org.commands.execute(SYSTEM, "org.Member", "invite", {"email": f"p{n}@test.example", "groups": []})
        for n in range(4)
    ]
    results = _together(*calls)
    assert not [r for r in results if isinstance(r, Exception)], results


def test_a_log_with_the_same_person_twice_is_followed_and_rebuilt(client, org, issuer):
    """What an org up to 0.401.2 may have in its log: the first invitation is the member."""
    from tgzr.orgs.eventstore import AppendContext
    from tgzr.orgs.org.builtin.members import Member

    context, email = AppendContext(actor="org|members", module="org"), "zoe@test.example"
    first, second = Member(email=email, groups=["reader"]), Member(email=email, groups=["reader"])
    org.store.append_aggregates(first, context=context)
    org.store.append_aggregates(second, context=context)
    for m in (first, second):
        m._activate(ISSUER, "zoe", "Zoe", email)
        org.store.append_aggregates(m, context=context)

    def check(state: str) -> None:
        sync_members(org)
        assert org.followers.status()["org.members"]["status"] == "running"
        rec = org.member_book.by_identity(ISSUER, "zoe")
        assert (rec.id, rec.state) == (str(first.id), state)
        assert org.member_book.by_ids([str(second.id)]) == []

    check("active")
    assert org.member_book.look_up(email, org.store.read)[0] == str(first.id)
    org.projections.get("org.members").rebuild()
    check("active")
    assert me(client, issuer.token(sub="zoe")).status_code == 200
    # Removed means removed: the invitation left out lets nobody back in.
    admin = bearer(issuer.token())
    assert set_policy(client, issuer, open=True, groups=["reader"]).status_code == 200
    assert post_path(client, cmd(str(first.id), "remove"), json={}, headers=admin).status_code == 200
    check("removed")
    r = me(client, issuer.token(sub="zoe", extra={"jti": "after"}))
    assert r.status_code == 403 and "was removed" in r.json()["detail"]
    # Nor while the list is being rebuilt: an empty table, at the start of the log.
    assert EMAILS.followed([], 0, org.store.read, email)[0] is None
    org.projections.get("org.members").rebuild()
    check("removed")
    assert me(client, issuer.token(sub="zoe", extra={"jti": "rebuilt"})).status_code == 403
