"""Built-in avatars (V3-D81): members set their picture, anyone reads it, erasure forgets it."""

from __future__ import annotations

import pytest
from org_conftest import add_member, member_token
from tgzr.orgs.org.modules import CommandRejected


def query(org, principal, members):
    return org.queries.run(principal, "avatar", "avatars", {"members": members})


@pytest.fixture
def bob(org, issuer):
    org.seed_access()
    p = org.authenticator.authenticate(member_token(org, issuer, "bob", "member"))
    org.catch_up()
    return p


def _events(org):
    return [e for e in org.store.read(after=0, limit=10_000) if e.event_type == "avatar.Avatar.PictureSet"]


def test_a_member_sets_their_picture_and_anyone_reads_it(org, bob):
    me = org.member_book.by_identity(bob.issuer, bob.subject).id
    other = add_member(org, "carol", "member")
    assert [r.model_dump() for r in query(org, bob, [me, other])] == [
        {"member": me, "picture": None},
        {"member": other, "picture": None},
    ]
    org.commands.execute(bob, "avatar.Avatar", "set_picture", {"picture": "https://id.example/bob.png"})
    org.commands.execute(bob, "avatar.Avatar", "set_picture", {"picture": "https://id.example/bob.png"})
    org.catch_up()
    assert len(_events(org)) == 1  # the same picture again records nothing
    assert query(org, bob, [me])[0].picture == "https://id.example/bob.png"


def test_only_http_pictures(org, bob):
    with pytest.raises(Exception):  # noqa: B017,PT011 - the payload is refused before the handler
        org.commands.execute(bob, "avatar.Avatar", "set_picture", {"picture": "javascript:alert(1)"})


def test_services_have_no_avatar(org):
    from tgzr.orgs.org.auth import system_principal

    with pytest.raises(CommandRejected):
        org.commands.execute(system_principal("test"), "avatar.Avatar", "set_picture", {"picture": None})


def test_erasing_the_member_erases_the_picture(org, bob):
    me = org.member_book.by_identity(bob.issuer, bob.subject).id
    org.commands.execute(bob, "avatar.Avatar", "set_picture", {"picture": "https://id.example/bob.png"})
    org.catch_up()
    result = org.erase_subject(me)
    assert "avatar.avatars" in result["rebuilt"]
    assert query(org, bob, [me])[0].picture is None
