"""The talky module (V3-D76): conversations about entities, mentions, replies and threads,
reactions, following, read markers, retention and prunes, images and their terms."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import tgzr.orgs.modules.talky.server as talky_server
from org_conftest import *  # noqa: F403 - the org fixtures (org, issuer...)
from org_conftest import ISSUER, make_org_settings, member_token
from tgzr.orgs.eventstore import AggregateNotFound, EventFilter
from tgzr.orgs.org.auth import Forbidden, system_principal
from tgzr.orgs.org.modules import CommandRejected

A = system_principal("test")


@pytest.fixture
def org_settings(config, tmp_path):
    return make_org_settings(config, tmp_path, blob_store="local", blob_dir=str(tmp_path / "blobs"))


@pytest.fixture
def first_party_modules():
    return [talky_server.module]


class Member:
    def __init__(self, org, issuer, sub: str) -> None:
        self.org = org
        self.token = member_token(org, issuer, sub, "member")
        self.principal = org.authenticator.authenticate(self.token)
        self.id = org.member_book.by_identity(ISSUER, sub).id
        self.sub = sub

    def cmd(self, stream: str, command: str, payload: dict, aggregate_id: str | None = None) -> str:
        res = self.org.commands.execute(self.principal, f"talky.{stream}", command, payload, aggregate_id)
        self.org.catch_up()
        return res.aggregate_id

    def post(self, entity_id: str, body: str = "hello", **kw) -> str:
        return self.cmd("Message", "post", {"entity_id": entity_id, "body": body, **kw})

    def q(self, name: str, params: dict | None = None):
        return self.org.queries.run(self.principal, "talky", name, params or {})

    def timeline(self, entity_id: str, **kw):
        return self.q("timeline", {"entity_id": entity_id, **kw})

    @property
    def headers(self) -> dict[str, str]:
        return {"authorization": f"Bearer {self.token}"}


def grant(org, entity_id: str, relation: str, member: Member) -> None:
    org.commands.execute(
        A,
        "access.Tuple",
        "grant",
        {"object": f"entity:{entity_id}", "relation": relation, "subject": f"user:{ISSUER}|{member.sub}"},
    )
    org.catch_up()


@pytest.fixture
def place(org, issuer):
    """PX > SH010; ada contributes to PX, ben views PX, cy contributes to SH010 only, dan
    manages PX, eve has nothing."""
    org.seed_access()
    org.seed_entity_types()
    org.commands.execute(
        A, "entities.EntityType", "define", {"name": "shot", "title": "Shot", "allowed_parents": ["project"]}
    )
    org.catch_up()

    def make(t, code, parent=None):
        return org.commands.execute(
            A, "entities.Entity", "create", {"type": t, "code": code, "parent_id": parent}
        ).aggregate_id

    px = make("project", "PX")
    org.catch_up()
    sh = make("shot", "SH010", px)
    org.catch_up()
    people = {n: Member(org, issuer, n) for n in ("ada", "ben", "cy", "dan", "eve")}
    grant(org, px, "contributor", people["ada"])
    grant(org, px, "viewer", people["ben"])
    grant(org, sh, "contributor", people["cy"])
    grant(org, px, "manager", people["dan"])
    return {"px": px, "sh": sh, **people}


def test_messages_of_a_deleted_member_do_not_show_their_id(org, place):
    """A removed member invited again is a new member: the old one's messages have no name."""
    ada, ben, px = place["ada"], place["ben"], place["px"]
    first = ada.post(px, "one")
    ada.post(px, "two", reply_to=first)
    email = org.member_book.by_identity(ISSUER, "ada").email
    admin = system_principal("test", ("*",))
    org.commands.execute(admin, "org.Member", "remove", {}, ada.id)
    org.commands.execute(admin, "org.Member", "invite", {"email": email})
    org.catch_up()
    rows = {r.body: r for r in ben.timeline(px)}
    assert {r.author_name for r in rows.values()} == {"deleted user"}
    assert rows["two"].reply_to.author_name == "deleted user"


def test_the_first_message_starts_the_conversation(place):
    ada, ben, px = place["ada"], place["ben"], place["px"]
    info = ada.q("conversation_for", {"entity_id": px})
    assert (info.entity_id, info.exists, info.can_create, info.can_post) == (None, False, True, True)
    mid = ada.post(px, "First **note**")
    [row] = ben.timeline(px)
    assert (row.id, row.body, row.author_name, row.deleted) == (mid, "First **note**", "ada", False)
    info = ben.q("conversation_for", {"entity_id": px})
    assert (info.entity_id, info.exists, info.can_post, info.followers) == (px, True, False, 1)
    with pytest.raises(Forbidden):
        ben.post(px, "a viewer cannot post")


def test_strangers_see_nothing(place):
    ada, eve, px = place["ada"], place["eve"], place["px"]
    mid = ada.post(px)
    with pytest.raises(Forbidden):
        eve.timeline(px)
    with pytest.raises(AggregateNotFound):
        eve.q("conversation_for", {"entity_id": px})
    with pytest.raises(AggregateNotFound):
        eve.q("message", {"id": mid})
    with pytest.raises(Forbidden):
        eve.cmd("Message", "react", {"emoji": "👍"}, mid)


def test_an_entity_without_a_conversation_shows_its_closest_visible_ancestor(place):
    ada, cy, px, sh = place["ada"], place["cy"], place["px"], place["sh"]
    ada.post(px, "On the project")
    info = ada.q("conversation_for", {"entity_id": sh})
    assert (info.asked_entity_id, info.entity_id, info.exists, info.is_ancestor) == (sh, px, False, True)
    # cy reads SH010 only: PX's conversation is not shown to them
    info = cy.q("conversation_for", {"entity_id": sh})
    assert (info.entity_id, info.can_create) == (None, True)
    cy.post(sh, "Shot notes")
    assert ada.q("conversation_for", {"entity_id": sh}).entity_id == sh
    # a message posted on PX while SH010 was asked for carries it
    mid = ada.post(px, "about the shot", asked_entity_id=sh)
    assert ada.q("message", {"id": mid}).asked_entity_id == sh
    with pytest.raises(CommandRejected, match="is not under"):
        ada.post(sh, "wrong way", asked_entity_id=px)


def test_a_contributor_without_create_cannot_start_one(org, place, monkeypatch):
    ada, px = place["ada"], place["px"]
    real = talky_server.module  # the binding is the module's default: refuse it here
    ctx = org.commands.module_context("talky")
    allows = ctx.allows
    monkeypatch.setattr(
        type(ctx), "allows", lambda self, p, perm, obj="org:self": perm != "talky:create" and allows(p, perm, obj)
    )
    with pytest.raises(CommandRejected, match="talky:create"):
        ada.post(px)
    monkeypatch.undo()
    ada.post(px)
    del real


def test_replies_quote_and_threads_have_one_level(place):
    ada, cy, dan, px = place["ada"], place["cy"], place["dan"], place["px"]
    root = ada.post(px, "Root message")
    reply = dan.post(px, "Agreed", reply_to=root)
    t1 = dan.post(px, "in the thread", thread_root=root)
    ada.post(px, "also in the thread", thread_root=root)
    main = ada.timeline(px)
    assert [m.id for m in main] == [root, reply]  # threads stay on the side
    assert main[0].thread_count == 2 and main[1].reply_to.excerpt == "Root message"
    assert main[1].reply_to.author_name == "ada"
    thread = ada.timeline(px, thread_root=root)
    assert [m.body for m in thread] == ["in the thread", "also in the thread"]
    with pytest.raises(CommandRejected, match="one level"):
        ada.post(px, "deeper", thread_root=t1)
    other = cy.post(place["sh"], "elsewhere")
    with pytest.raises(CommandRejected, match="another conversation"):
        ada.post(px, "cross", reply_to=other)


def test_mentions_notify_readers_only_and_feed_attention(org, place):
    ada, ben, cy, eve, px = place["ada"], place["ben"], place["cy"], place["eve"], place["px"]
    warnings = ada.q("check_mentions", {"entity_id": px, "body": f"@[ben](member:{ben.id}) @[eve](member:{eve.id})"})
    assert [(w.token, w.reason) for w in warnings] == [(f"member:{eve.id}", "cannot read this conversation")]
    mid = ada.post(px, f"Look @[ben](member:{ben.id}) and @[eve](member:{eve.id})")
    row = ada.q("message", {"id": mid})
    assert row.mentions == [f"member:{ben.id}", f"member:{eve.id}"]
    [m] = ben.q("mentions")
    assert (m.message.id, m.entity_name, m.unread) == (mid, "PX", True)
    assert m.message.posted_at.tzinfo is not None  # SQLite forgets the zone: a client would show another hour
    assert eve.q("mentions") == [] and cy.q("mentions") == []
    assert talky_server._attention(_qctx(org, ben)) == 1
    # mentioned: ben follows now
    [conv] = ben.q("conversations")
    assert (conv.entity_id, conv.level, conv.unread, conv.unread_mentions) == (px, "mentions", 1, 1)
    assert conv.entity_type == "Project" and conv.entity_icon
    assert conv.last_message_at is not None and conv.last_message_at.tzinfo is not None
    ben.cmd("ReadMarker", "mark_read", {"entity_id": px, "read_until": row.posted_at.isoformat()})
    assert talky_server._attention(_qctx(org, ben)) == 0
    [conv] = ben.q("conversations")
    assert (conv.unread, conv.unread_mentions) == (0, 0)
    assert ben.q("mentions")[0].unread is False


def _qctx(org, member: Member):
    from tgzr.orgs.org.modules.context import QueryCtx

    conn = org.read_engine.connect()
    return QueryCtx(org.commands.module_context("talky"), member.principal, conn)


def test_here_mentions_followers_and_needs_the_permission(place):
    ada, ben, dan, px = place["ada"], place["ben"], place["dan"], place["px"]
    ada.post(px, "start")
    dan.post(px, "joining")
    ben.cmd("Conversation", "follow", {"entity_id": px, "level": "all"})
    mid = ada.post(px, "@here meeting at 3")
    assert {m.message.id for m in ben.q("mentions")} == {mid}
    assert {m.message.id for m in dan.q("mentions")} == {mid}
    assert ada.q("mentions") == []  # not the author
    # muted followers are not notified
    ben.cmd("Conversation", "follow", {"entity_id": px, "level": "none"})
    mid2 = ada.post(px, "@here again")
    assert mid2 not in {m.message.id for m in ben.q("mentions")}


def test_group_mentions_expand_to_readers(org, place):
    ada, ben, eve, px = place["ada"], place["ben"], place["eve"], place["px"]
    for who in (ben, eve):
        org.commands.execute(
            A,
            "access.Tuple",
            "grant",
            {"object": "group:layout", "relation": "member", "subject": f"user:{ISSUER}|{who.sub}"},
        )
    org.catch_up()
    [w] = ada.q("check_mentions", {"entity_id": px, "body": "@[layout](group:layout)"})
    assert w.reason == "1 of its members cannot read this conversation"
    mid = ada.post(px, "@[layout](group:layout) please check")
    assert [m.message.id for m in ben.q("mentions")] == [mid]
    assert eve.q("mentions") == []


def test_edit_delete_and_moderation(place):
    ada, cy, dan, px = place["ada"], place["cy"], place["dan"], place["px"]
    mid = ada.post(px, "typo")
    ada.cmd("Message", "edit", {"body": "fixed"}, mid)
    row = ada.q("message", {"id": mid})
    assert (row.body, row.edited_at is not None) == ("fixed", True)
    with pytest.raises(AggregateNotFound):
        dan.cmd("Message", "edit", {"body": "not mine"}, mid)
    other = ada.post(px, "to be moderated")
    dan.cmd("Message", "delete", {}, other)  # a manager moderates
    row = ada.q("message", {"id": other})
    assert (row.deleted, row.body) == (True, None)
    with pytest.raises(CommandRejected, match="deleted"):
        ada.cmd("Message", "edit", {"body": "again"}, other)
    cy_msg = cy.post(place["sh"], "mine")
    cy.cmd("Message", "delete", {}, cy_msg)  # the author deletes their own
    assert cy.q("message", {"id": cy_msg}).deleted


def test_deleting_erases_the_message_key(org, place):
    ada, dan, px = place["ada"], place["dan"], place["px"]
    mid = ada.post(px, "secret plan")
    assert not org.keystore.is_erased(f"talky-message:{mid}")
    dan.cmd("Message", "delete", {}, mid)
    assert org.keystore.is_erased(f"talky-message:{mid}")
    [posted] = org.store.read(
        after=0, limit=10, filter=EventFilter.of(stream_ids=[mid], event_types=["talky.Message.Posted"])
    )
    assert posted.data.get("body") is None  # unreadable now


def test_reactions(place):
    ada, ben, dan, px = place["ada"], place["ben"], place["dan"], place["px"]
    mid = ada.post(px)
    dan.cmd("Message", "react", {"emoji": "👍"}, mid)
    ada.cmd("Message", "react", {"emoji": "👍"}, mid)
    ada.cmd("Message", "react", {"emoji": "👍"}, mid)  # once each
    ada.cmd("Message", "react", {"emoji": "🎉"}, mid)
    row = ben.q("message", {"id": mid})
    assert row.reactions == {"👍": sorted([ada.id, dan.id]), "🎉": [ada.id]}
    ada.cmd("Message", "unreact", {"emoji": "👍"}, mid)
    assert ben.q("message", {"id": mid}).reactions["👍"] == [dan.id]
    with pytest.raises(Forbidden):
        ben.cmd("Message", "react", {"emoji": "👍"}, mid)  # a viewer


def test_follow_and_unfollow(place):
    ada, ben, px = place["ada"], place["ben"], place["px"]
    with pytest.raises(CommandRejected, match="no conversation"):
        ben.cmd("Conversation", "follow", {"entity_id": px})
    ada.post(px)
    ben.cmd("Conversation", "follow", {"entity_id": px, "level": "all"})
    assert ben.q("conversation_for", {"entity_id": px}).level == "all"
    ben.cmd("Conversation", "unfollow", {"entity_id": px})
    assert ben.q("conversation_for", {"entity_id": px}).level is None
    # once unfollowed, a mention notifies but does not make them follow again
    ada.post(px, f"@[ben](member:{ben.id})")
    assert ben.q("conversation_for", {"entity_id": px}).level is None
    assert len(ben.q("mentions")) == 1


def _age(org, mid: str, days: int) -> None:
    """Pretend a message was posted ``days`` ago (the projection's time)."""
    from sqlalchemy import update

    when = datetime.now(UTC) - timedelta(days=days)
    m = talky_server.messages
    with org.engine.begin() as conn:
        conn.execute(update(m).where(m.c.id == mid).values(posted_at=when))


def test_retention_hides_then_erases_old_messages(org, place):
    ada, px = place["ada"], place["px"]
    old = ada.post(px, "very old")
    keep = ada.post(px, "recent")
    _age(org, old, 200)
    assert [m.id for m in ada.timeline(px)] == [keep]  # hidden at once
    assert org.keystore.is_erased(f"talky-message:{old}") is False
    ada.post(px, "a new post runs the purge")
    assert org.keystore.is_erased(f"talky-message:{old}")
    assert org.keystore.is_erased(f"talky-message:{keep}") is False
    from sqlalchemy import select

    with org.read_engine.connect() as conn:
        ids = set(conn.execute(select(talky_server.messages.c.id)).scalars())
    assert old not in ids and keep in ids


def test_retention_follows_the_org_setting(org, place):
    ada, px = place["ada"], place["px"]
    mid = ada.post(px, "ten days old")
    _age(org, mid, 10)
    org.commands.execute(
        A, "settings.Value", "set", {"entity_id": None, "key": "talky.retention", "values": {"retention_days": 7}}
    )
    org.catch_up()
    assert ada.timeline(px) == []
    assert ada.q("conversation_for", {"entity_id": px}).retention_days == 7


def test_prune_before_a_date(org, place):
    ada, dan, px = place["ada"], place["dan"], place["px"]
    old = ada.post(px, "old")
    _age(org, old, 3)
    new = ada.post(px, "new")
    with pytest.raises(Forbidden):
        ada.cmd("Conversation", "prune", {"entity_id": px, "before": datetime.now(UTC).isoformat()})
    dan.cmd("Conversation", "prune", {"entity_id": px, "before": (datetime.now(UTC) - timedelta(days=1)).isoformat()})
    assert [m.id for m in ada.timeline(px)] == [new]
    assert org.keystore.is_erased(f"talky-message:{old}")
    with pytest.raises(CommandRejected, match="future"):
        dan.cmd(
            "Conversation", "prune", {"entity_id": px, "before": (datetime.now(UTC) + timedelta(days=1)).isoformat()}
        )


def _upload(client, member: Member, entity_id: str, data: bytes = b"png") -> str:
    r = client.post(
        "/blobs",
        content=data,
        headers={**member.headers, "content-type": "image/png"},
        params={"for": f"talky.attachments@entity:{entity_id}"},
    )
    assert r.status_code == 201, r.text
    return r.json()["sha256"]


def test_images_need_the_terms_and_the_setting(org, client, place):
    ada, ben, eve, px = place["ada"], place["ben"], place["eve"], place["px"]
    sha = _upload(client, ada, px)
    att = {"sha256": sha, "content_type": "image/png", "size": 3, "name": "a.png"}
    with pytest.raises(CommandRejected, match="uploaded_images") as e:
        ada.post(px, "", attachments=[att])
    assert e.value.reason == "agreement_required"
    org.commands.execute(ada.principal, "terms.Agreement", "agree", {"name": "uploaded_images", "version": 1})
    org.catch_up()
    assert ada.q("conversation_for", {"entity_id": px}).max_image_bytes == org.settings.max_blob_bytes
    mid = ada.post(px, "", attachments=[att])
    assert ben.q("message", {"id": mid}).attachments[0].sha256 == sha
    assert client.get(f"/blobs/{sha}", headers=ben.headers).status_code == 200  # a viewer of PX
    assert client.get(f"/blobs/{sha}", headers=eve.headers).status_code == 403
    # a blob uploaded elsewhere cannot be referenced here
    other = _upload(client, place["cy"], place["sh"], b"other")
    with pytest.raises(CommandRejected, match="not uploaded for this conversation"):
        ada.post(px, "", attachments=[{**att, "sha256": other}])
    # turned off on PX: no new images, and existing ones stay
    org.commands.execute(
        A, "settings.Value", "set", {"entity_id": px, "key": "talky.attachments", "values": {"enabled": False}}
    )
    org.catch_up()
    assert ada.q("conversation_for", {"entity_id": px}).attachments_enabled is False
    with pytest.raises(CommandRejected, match="turned off") as e:
        ada.post(px, "", attachments=[att])
    assert e.value.reason == "attachments_disabled"
    assert ben.q("message", {"id": mid}).attachments


def test_images_are_off_when_the_org_stores_no_files(org, client, place, monkeypatch):
    ada, px = place["ada"], place["px"]
    org.commands.execute(ada.principal, "terms.Agreement", "agree", {"name": "uploaded_images", "version": 1})
    sha = _upload(client, ada, px)
    monkeypatch.setattr(org, "blobs", None)  # the setting stays on
    assert ada.q("conversation_for", {"entity_id": px}).attachments_enabled is False
    with pytest.raises(CommandRejected) as e:
        ada.post(px, "", attachments=[{"sha256": sha, "content_type": "image/png", "size": 3}])
    assert e.value.reason == "attachments_disabled"
    r = client.post(
        "/blobs",
        content=b"png",
        headers={**ada.headers, "content-type": "image/png"},
        params={"for": f"talky.attachments@entity:{px}"},
    )
    assert r.status_code == 404 and "does not store files" in r.json()["detail"]


def test_deleting_the_last_message_showing_an_image_deletes_it(org, client, place):
    ada, dan, px = place["ada"], place["dan"], place["px"]
    org.commands.execute(ada.principal, "terms.Agreement", "agree", {"name": "uploaded_images", "version": 1})
    sha = _upload(client, ada, px)
    att = {"sha256": sha, "content_type": "image/png", "size": 3}
    first = ada.post(px, "", attachments=[att])
    second = ada.post(px, "again", attachments=[att])
    dan.cmd("Message", "delete", {}, first)
    assert org.blobs.open(sha) is not None  # still shown by the second
    dan.cmd("Message", "delete", {}, second)
    assert org.blobs.open(sha) is None


def test_a_message_needs_text_or_an_image(place):
    with pytest.raises(CommandRejected, match="text or an image"):
        place["ada"].post(place["px"], "   ")


def test_mention_tokens():
    from tgzr.orgs.modules.talky.contract import mention_tokens

    body = "@[Ann](member:42) see #[SH010](entity:e1) @here and @[Ann](member:42) @[layout](group:layout) me@here"
    assert mention_tokens(body) == ["member:42", "entity:e1", "here", "group:layout"]


def test_module_context_people_and_erasure_helpers(org, place):
    from tgzr.orgs.org.modules.context import OwnershipError

    ctx = org.commands.module_context("talky")
    px, sh = f"entity:{place['px']}", f"entity:{place['sh']}"
    assert ctx.member_allows(place["ben"].id, "talky:read", px)
    assert ctx.member_allows(place["ben"].id, "talky:read", sh)  # inherited from PX
    assert not ctx.member_allows(place["ben"].id, "talky:post", px)
    assert not ctx.member_allows(place["cy"].id, "talky:read", px)
    assert not ctx.member_allows("no-such-member", "talky:read", px)
    with pytest.raises(OwnershipError, match="its own data subjects"):
        ctx.erase_subjects([place["ada"].id])
    mid = place["ada"].post(place["px"])
    assert ctx.erase_subjects([f"talky-message:{mid}"]) == 1
    assert ctx.erase_subjects([f"talky-message:{mid}"]) == 0
