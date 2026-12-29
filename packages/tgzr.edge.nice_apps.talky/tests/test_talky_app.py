"""The Talky app in the client's shell (NiceGUI's user simulation), against a live org with the
talky module: alice uses the client, bob acts from the org's side (V3-D76)."""

from __future__ import annotations

import time
from importlib.metadata import entry_points
from types import SimpleNamespace

import pytest
import tgzr.orgs.modules.talky.server
from nc_helpers import FakeAgent, client_runtime, entity_menu_elsewhere, until, wait_until
from nc_live import *  # noqa: F403 - the live org fixtures
from nicegui import run, ui
from nicegui.testing import User
from org_conftest import ISSUER
from tgzr.edge.nice_apps.talky import TalkyPlugin, drafts, view, views
from tgzr.edge.nice_apps.talky.app import (
    Conversation,
    ConversationRef,
    Inbox,
    _open,
    app,
    inbox,
    panel,
    pictures,
    preferences,
)
from tgzr.edge.nice_client.actions import ActionBar
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP
from tgzr.edge.nice_client.ui import build_ui, prepare
from tgzr.libs.nice.layout.follow_bottom import FollowBottom
from tgzr.orgs.modules.talky.contract import Attachment
from tgzr.orgs.org.auth import system_principal

A = system_principal("test")

# A host app standing in for any page that shows entities: its toolbar is the client's Context page's
# (an entity context where "Talk about this" is declared), and lists it.
host = NiceApp("talkyhost", title="Host", client_api=">=4,<5")
entity_bar = "manage.context"
shown_entity: dict[str, EntityRef] = {}


@host.page("/")
def host_page() -> None:
    ui.label("Host page").mark("host-page")
    ActionBar(entity_bar, item=lambda: shown_entity.get("ref"))


@pytest.fixture
def first_party_modules():
    return [tgzr.orgs.modules.talky.server.module]


def test_the_entry_point_is_declared():
    [ep] = [e for e in entry_points(group=ENTRY_POINT_GROUP) if e.name == "talky"]
    assert ep.load() is TalkyPlugin and TalkyPlugin().get_app() is app
    assert len(app.right_panel_handlers) == 1
    assert set(app.actions) >= {
        "talk_about",
        "show_in_entity_browser",
        "reply",
        "thread",
        "react",
        "copy",
        "copy_link",
        "edit",
        "delete",
    }
    assert list(app.pages) == ["/", "/mentions", "/preferences", "/c/{entity_id}"]
    assert [h.stream_types for h in app.org_event_handlers] == [
        ("talky.Message", "talky.Conversation", "talky.ReadMarker"),
        ("access.Tuple", "org.Member"),
    ]
    assert sorted(h.topic for h in app.live_handlers) == ["org.presence", "talky.typing"]


class Side:
    """The org side: ids, bob's posts."""

    def __init__(self, org, issuer, ids) -> None:
        self.org = org
        self.ids = ids
        self.alice = org.member_book.by_identity(ISSUER, "alice").id
        self.bob_principal = org.authenticator.authenticate(issuer.token(sub="bob"))
        self.bob = org.member_book.by_identity(ISSUER, "bob").id

    def post(self, entity_id: str, body: str, **kw) -> str:
        res = self.org.commands.execute(
            self.bob_principal, "talky.Message", "post", {"entity_id": entity_id, "body": body, **kw}
        )
        return res.aggregate_id


def _grant(org, entity_id: str, relation: str, sub: str) -> None:
    org.commands.execute(
        A,
        "access.Tuple",
        "grant",
        {"object": f"entity:{entity_id}", "relation": relation, "subject": f"user:{ISSUER}|{sub}"},
    )


@pytest.fixture
def started(nc_live, org, issuer):
    url, ids = nc_live
    org.authenticator.authenticate(issuer.token(sub="bob"))  # bob is a member
    for sub in ("alice", "bob"):
        _grant(org, ids["PX"], "contributor", sub)
    rt = client_runtime(url, issuer.token(sub="alice"), plugins=[app, host], agent=FakeAgent())
    prepare(rt)
    build_ui(rt)
    fresh, fresh_inbox = Conversation(), Inbox()  # process-wide: not the last test's
    for f in Conversation.__dataclass_fields__:
        setattr(panel, f, getattr(fresh, f))
    for f in Inbox.__dataclass_fields__:
        setattr(inbox, f, getattr(fresh_inbox, f))
    fresh.close()
    assert rt.session is not None and rt.session.signed_in()
    wait_until(lambda: rt.document_push is not None and rt.document_push.connected)
    side = Side(org, issuer, ids)
    yield rt, side
    if rt.live is not None:
        rt.live.stop()
    if rt.document_push is not None:
        rt.document_push.stop()
    if rt.document_sync is not None:
        rt.document_sync.cancel()


async def _talk_about(user: User, entity: EntityRef) -> None:
    shown_entity["ref"] = entity
    await user.open("/apps/talkyhost")
    await user.should_see(marker="host-page", retries=60)
    await user.should_see(marker="action-talky.talk_about", retries=100)  # once the org's modules are read
    user.find(marker="action-talky.talk_about").click()
    await user.should_see(marker="talky-title", retries=60)


async def _send(user: User, text: str) -> None:
    await user.should_see(marker="talky-input", retries=60)
    [box] = user.find(marker="talky-input").elements
    box.area.set_value(text)  # type: ignore[attr-defined]
    user.find(marker="talky-send").click()


async def test_talk_about_opens_the_panel_and_the_first_message_starts_it(user: User, started):
    rt, side = started
    await _talk_about(user, EntityRef(id=side.ids["PX"], type="project", code="PX"))
    await user.should_see(marker="talky-none-yet", retries=60)
    await _send(user, "First note on **PX**")
    await until(lambda: any(r.body == "First note on **PX**" for r in panel.rows), timeout=10)
    await user.should_see("First note on", retries=60)
    assert panel.info is not None and panel.info.exists and panel.me == side.alice
    # the timeline keeps its last message in view (the thread has its own, hidden until opened)
    [timeline_follower] = user.find(kind=FollowBottom).elements
    assert any(a.default_slot.children[-1] is timeline_follower for a in user.find(marker="talky-timeline").elements)


async def test_the_image_picker_follows_the_orgs_blob_store(user: User, started, org, monkeypatch):
    """The button shows only when the org stores files (the module tests cover "off"), and
    the picker refuses files larger than the org accepts."""
    rt, side = started
    monkeypatch.setattr(org, "blobs", object())  # this test org stores no files: pretend it does
    await _talk_about(user, EntityRef(id=side.ids["PX"], type="project", code="PX"))
    await user.should_see(marker="talky-attach", retries=60)
    [upload] = user.find(marker="talky-upload").elements
    assert upload.props["max-file-size"] == org.settings.max_blob_bytes


async def test_a_message_from_someone_else_shows_live_and_mentions_notify(user: User, started):
    rt, side = started
    px = side.ids["PX"]
    side.post(px, "Hello from bob")
    await _talk_about(user, EntityRef(id=px, type="project", code="PX"))
    await user.should_see("Hello from bob", retries=60)
    mid = side.post(px, f"Ping @[alice](member:{side.alice})")
    await until(lambda: any(r.id == mid for r in panel.rows), timeout=10)  # the org event, no reload
    await until(lambda: mid in inbox.known_mentions, timeout=10)
    await user.should_see(marker=f"talky-message-{mid}", retries=60)


async def test_an_entity_without_one_shows_its_ancestor_and_can_start_its_own(user: User, started):
    rt, side = started
    px, t1 = side.ids["PX"], side.ids["T1"]
    side.post(px, "On the project")
    await _talk_about(user, EntityRef(id=t1, type="task", code="T1"))
    await user.should_see(marker="talky-ancestor", retries=60)
    await user.should_see("⚠️ PX / T1 has no conversation yet.", retries=60)  # a path, not a name
    await user.should_see("On the project", retries=60)
    user.find(marker="talky-start-own").click()
    await user.should_see(marker="talky-back-ancestor", retries=60)
    await user.should_not_see("On the project", retries=20)  # the ancestor's messages are gone
    assert panel.rows == []
    await _send(user, "Task notes")
    await until(lambda: panel.info is not None and panel.info.entity_id == t1 and panel.info.exists, timeout=10)
    await until(lambda: [r.body for r in panel.rows] == ["Task notes"], timeout=10)


async def test_another_member_never_sees_what_the_first_one_read(user: User, started, issuer):
    """Signed in as someone who may not read the conversation: nothing of it stays shown, and
    it shows once they are granted access (the org's access events)."""
    from tgzr.orgs.connect.tokens import StaticToken

    rt, side = started
    px = side.ids["PX"]
    side.post(px, "Only for the project's people")
    await _talk_about(user, EntityRef(id=px, type="project", code="PX"))
    await user.should_see("Only for the project's people", retries=60)

    from org_conftest import add_member

    add_member(side.org, "carol")  # a member, no relation
    [tokens] = [v for v in vars(rt.session).values() if isinstance(v, StaticToken)]
    tokens._token = issuer.token(sub="carol")
    await run.io_bound(panel.reload)  # what a window connecting does
    await user.should_see("You cannot read this conversation.", retries=60)
    await user.should_not_see("Only for the project's people", retries=20)
    assert panel.rows == [] and panel.info is None and panel.watched is None

    _grant(side.org, px, "viewer", "carol")
    await user.should_see("Only for the project's people", retries=150)
    assert panel.me == side.org.member_book.by_identity(ISSUER, "carol").id


async def test_another_member_never_sees_the_names_of_parents_hidden_from_them(user: User, started, issuer):
    from org_conftest import add_member
    from tgzr.orgs.connect.tokens import StaticToken

    rt, side = started
    px, t1 = side.ids["PX"], side.ids["T1"]
    side.post(t1, "On the task")
    await _talk_about(user, EntityRef(id=t1, type="task", code="T1"))
    await until(lambda: panel.path_of(t1).startswith("PX"), timeout=10)  # alice sees the project

    add_member(side.org, "carol")
    _grant(side.org, t1, "viewer", "carol")  # the task only, not the project above it
    [tokens] = [v for v in vars(rt.session).values() if isinstance(v, StaticToken)]
    tokens._token = issuer.token(sub="carol")
    await run.io_bound(panel.reload)
    await until(lambda: panel.me == side.org.member_book.by_identity(ISSUER, "carol").id, timeout=10)
    assert panel.path_of(t1) == "T1" and px not in panel.refs
    assert "/" not in panel.label_of(t1)


async def test_a_member_who_cannot_start_one_is_told_to_ask_a_moderator(user: User, started, issuer):
    from org_conftest import add_member
    from tgzr.orgs.connect.tokens import StaticToken

    rt, side = started
    px, t1 = side.ids["PX"], side.ids["T1"]
    side.post(px, "On the project")
    add_member(side.org, "carol")
    _grant(side.org, px, "viewer", "carol")  # reads, may not start conversations
    [tokens] = [v for v in vars(rt.session).values() if isinstance(v, StaticToken)]
    tokens._token = issuer.token(sub="carol")
    await _talk_about(user, EntityRef(id=t1, type="task", code="T1"))
    await user.should_see(marker="talky-ask-moderator", retries=60)
    await user.should_see("Ask a moderator to create the discussion.", retries=10)
    await user.should_not_see(marker="talky-start-own")


async def test_the_title_has_the_path_and_a_menu_and_a_name_click_mentions(user: User, started):
    rt, side = started
    px = side.ids["PX"]
    side.post(px, "First")
    side.post(px, "Second, under the same header")
    await _talk_about(user, EntityRef(id=px, type="project", code="PX"))
    await user.should_see("Second, under the same header", retries=60)
    await user.should_see(marker="talky-title-menu")
    assert len(user.find(marker="talky-author").elements) == 1  # the second message is grouped
    assert len(user.find(marker="talky-hover-time").elements) == 1
    user.find(marker="talky-author").click()
    [box] = user.find(marker="talky-input").elements
    assert (box.area.value or "").startswith("@bob")  # type: ignore[attr-defined]
    assert f"(member:{side.bob})" in box.text  # type: ignore[attr-defined]


async def test_the_title_and_the_list_say_the_names_and_the_type(user: User, started):
    rt, side = started
    px = side.ids["PX"]
    side.org.commands.execute(A, "entities.Entity", "rename", {"code": "PX", "name": "Project X"}, px)
    side.org.commands.execute(
        side.bob_principal, "talky.Message", "post", {"entity_id": px, "body": f"@[alice](member:{side.alice}) hi"}
    )
    await _talk_about(user, EntityRef(id=px, type="project", code="PX"))
    await until(lambda: any("Project X" in (e.text or "") for e in user.find(kind=ui.label).elements), timeout=10)
    await user.open("/apps/talky/")
    await user.should_see(marker=f"talky-conversation-{px}", retries=100)
    await user.should_see("Project ·", retries=60)


async def test_an_entity_named_in_a_message_opens_its_actions(user: User, started):
    rt, side = started
    px, t1 = side.ids["PX"], side.ids["T1"]
    side.post(px, f"See #[PX / T1](entity:{t1})")
    await _talk_about(user, EntityRef(id=px, type="project", code="PX"))
    await user.should_see("See", retries=60)
    # a click on the chip: render_mentions' on_click gets the mention id
    user.find(marker="talky-body", content="entity:").trigger("click", args=f"entity:{t1}")
    await user.should_see(marker=f"talky-entity-menu-{t1}", retries=20)


async def test_typing_shows_who_is_typing(user: User, started):
    rt, side = started
    px = side.ids["PX"]
    side.post(px, "start")
    await _talk_about(user, EntityRef(id=px, type="project", code="PX"))
    wait_until(lambda: rt.live is not None and rt.live.connected)
    time.sleep(0.3)  # the stream with the typing topic
    side.org.live.publish("talky.typing", f"entity:{px}", {"typing": True}, sender=side.bob)
    await user.should_see("bob is typing…", marker="talky-typing", retries=100)


async def test_reply_thread_react_and_delete_through_the_message_menu(user: User, started):
    from tgzr.edge.nice_client.actions import run_action

    rt, side = started
    px = side.ids["PX"]
    root = side.post(px, "Root")
    await _talk_about(user, EntityRef(id=px, type="project", code="PX"))
    await until(lambda: any(r.id == root for r in panel.rows), timeout=10)
    manager = app.context.manager
    from tgzr.edge.nice_apps.talky.views import ref

    row = next(r for r in panel.rows if r.id == root)
    await run_action(manager, "talky.reply", context="talky.message", item=ref(row, panel))
    assert panel.reply_to is not None and panel.reply_to.id == root
    await user.should_see(marker="talky-replying", retries=60)
    await _send(user, "Agreed")
    await until(lambda: any(r.reply_to and r.reply_to.id == root for r in panel.rows), timeout=10)
    await user.should_see(marker="talky-quote", retries=60)

    await run_action(manager, "talky.thread", context="talky.message", item=ref(row, panel))
    await user.should_see(marker="talky-thread", retries=60)
    await _send(user, "In the thread")
    await until(lambda: [r.body for r in panel.thread_rows] == ["In the thread"], timeout=10)
    user.find(marker="talky-thread-back").click()
    await until(lambda: panel.thread_root is None, timeout=5)
    await until(lambda: next(r for r in panel.rows if r.id == root).thread_count == 1, timeout=10)

    from tgzr.edge.nice_apps.talky import view

    await view.toggle_reaction(panel, next(r for r in panel.rows if r.id == root), "👍")
    await until(lambda: next(r for r in panel.rows if r.id == root).reactions == {"👍": [side.alice]}, timeout=10)

    mine = next(r for r in panel.rows if r.body == "Agreed")
    assert ref(mine, panel).mine
    import tgzr.edge.nice_apps.talky.actions as acts

    result = await acts._do(ref(mine, panel), rt.session.c, acts.contract.delete, {}, aggregate_id=mine.id)
    assert result is None, result.notify_text if hasattr(result, "notify_text") else result
    await until(lambda: next(r for r in panel.rows if r.id == mine.id).deleted, timeout=10)


async def test_the_quick_buttons_and_the_thread_side_of_the_large_view(user: User, started, monkeypatch):
    monkeypatch.setitem(view._split, "value", 60.0)  # kept by the process: not the last test's
    _rt, side = started
    px = side.ids["PX"]
    long = "Root " + "very long line " * 12 + "end"
    root, other = side.post(px, long), side.post(px, "Other")
    await _talk_about(user, EntityRef(id=px, type="project", code="PX"))
    await until(lambda: any(r.id == root for r in panel.rows), timeout=10)
    await user.should_see(marker=f"talky-message-{root}", retries=60)
    await user.should_not_see(marker=f"talky-quick-{root}")  # the drawer: only the menu

    await user.open(f"/apps/talky/c/{px}")
    await user.should_see(marker=f"talky-quick-{root}", retries=100)

    def inside(marker: str, container: str) -> bool:
        [large] = user.find(marker="talky-split").elements  # the drawer shows it too, without a split
        [holder] = [e for e in large.descendants() if container in e._markers]
        return any(marker in e._markers for e in holder.descendants())

    [page] = [c for c in _open if c is not panel and c.shown == px]
    for emoji in ("👍", "✅", "🙏", "❌"):
        await user.should_see(marker=f"talky-quick-{emoji}-{root}")

    def reactions() -> dict:
        return next(r for r in page.rows if r.id == root).reactions

    user.find(marker=f"talky-quick-✅-{root}").click()
    await until(lambda: reactions() == {"✅": [side.alice]}, timeout=10)
    await user.should_see(marker="talky-reaction-✅", retries=60)
    user.find(marker=f"talky-quick-✅-{root}").click()  # again: taken back
    await until(lambda: not reactions(), timeout=10)

    await user.should_not_see(marker="talky-reaction-✅", retries=60)
    user.find(marker=f"talky-quick-reply-{root}").click()
    await user.should_see(marker="talky-reply-quote", retries=60)
    [quote] = user.find(marker="talky-reply-quote").elements
    assert quote.text == long  # type: ignore[attr-defined]  # whole, not an excerpt
    user.find(marker="talky-reply-cancel").click()
    await user.should_not_see(marker="talky-replying", retries=60)

    # The message box is on the side it posts to; no other thread is offered meanwhile.
    assert inside("talky-bar", "talky-main-side")
    user.find(marker=f"talky-quick-thread-{root}").click()
    await user.should_not_see(marker=f"talky-quick-thread-{other}", retries=60)
    await user.should_see(marker=f"talky-quick-reply-{other}")
    [highlighted] = user.find(marker="talky-highlighted").elements
    assert f"talky-message-{root}" in highlighted._markers  # the thread's message
    assert inside("talky-bar", "talky-thread-side")
    [split] = user.find(marker="talky-split").elements
    assert split.props["limits"] == (25, 80) and split.value == 60  # type: ignore[attr-defined]
    split.value = 45  # type: ignore[attr-defined]
    user.find(marker="talky-thread-back").click()
    await user.should_see(marker=f"talky-quick-thread-{other}", retries=60)
    assert inside("talky-bar", "talky-main-side") and split.value == 100  # type: ignore[attr-defined]
    user.find(marker=f"talky-quick-thread-{other}").click()
    await until(lambda: split.value == 45, timeout=10)  # type: ignore[attr-defined]  # as it was left


async def test_the_preferences_turn_the_quick_buttons_off(user: User, started):
    _rt, side = started
    px = side.ids["PX"]
    root = side.post(px, "Root")
    try:
        await user.open("/apps/talky/preferences")
        await user.should_see(marker="talky-preferences-hover", retries=100)
        [switch] = user.find(marker="talky-preferences-hover").elements
        assert switch.value is True  # type: ignore[attr-defined]
        user.find(marker="talky-preferences-hover").click()
        await until(lambda: not preferences.load().hover_actions, timeout=5)
        await user.open(f"/apps/talky/c/{px}")
        await user.should_see(marker=f"talky-message-{root}", retries=100)
        await user.should_not_see(marker=f"talky-quick-{root}")
        await user.should_see(marker=f"talky-menu-{root}")
    finally:
        preferences.delete()


async def test_the_quick_buttons_follow_what_the_member_may_do():
    from datetime import datetime

    from nicegui.testing import user_simulation
    from tgzr.orgs.modules.talky.contract import MessageRow

    row = MessageRow.model_construct(id="m1", posted_at=datetime(2026, 1, 1))

    def root() -> None:
        def none(*_a) -> None: ...

        views.quick_buttons(row, on_react=none, on_reply=None, on_thread=none, compact=False)

    async with user_simulation(root) as user:
        await user.open("/")
        await user.should_see(marker="talky-quick-thread-m1")
        await user.should_not_see(marker="talky-quick-reply-m1")
        await user.should_not_see(marker="talky-quick-👍-m1")


async def test_a_page_s_message_menu_acts_on_the_page_not_the_drawer(user: User, started):
    """The right drawer and a page show the same conversation: Reply and Open thread from the
    page's menu (its MessageRef names the page's view) change the page's conversation."""
    from tgzr.edge.nice_apps.talky.views import ref
    from tgzr.edge.nice_client.actions import run_action

    rt, side = started
    px = side.ids["PX"]
    root = side.post(px, "Root")
    await _talk_about(user, EntityRef(id=px, type="project", code="PX"))
    await until(lambda: any(r.id == root for r in panel.rows), timeout=10)
    page = Conversation()
    try:
        await run.io_bound(page.open, EntityRef(id=px))
        row = next(r for r in page.rows if r.id == root)
        manager = app.context.manager
        await run_action(manager, "talky.reply", context="talky.message", item=ref(row, page))
        assert page.reply_to is not None and page.reply_to.id == root
        assert panel.reply_to is None
        await run_action(manager, "talky.thread", context="talky.message", item=ref(row, page))
        assert page.thread_root is not None and page.thread_root.id == root
        assert panel.thread_root is None
    finally:
        page.close()


async def test_the_pages_list_conversations_and_mentions_and_open_the_large_view(user: User, started):
    rt, side = started
    px, t1 = side.ids["PX"], side.ids["T1"]
    await user.open("/apps/talky/")  # the client follows the org's events from now on
    await user.should_see(marker="talky-tabs", retries=100)
    root = side.post(px, "Lighting notes")
    in_thread = side.post(px, f"@[alice](member:{side.alice}) look here", thread_root=root)
    side.org.commands.execute(
        side.bob_principal, "talky.Message", "post", {"entity_id": t1, "body": f"@[alice](member:{side.alice}) T1"}
    )
    await until(lambda: len(inbox.known_mentions) == 2, timeout=15)  # alice was mentioned twice
    await user.should_see(marker=f"talky-conversation-{px}", retries=100)
    await user.should_see(marker=f"talky-conversation-mentions-{px}", retries=60)
    await user.should_see(marker=f"talky-conversation-{t1}", retries=60)

    await user.open("/apps/talky/mentions")
    await user.should_see(marker=f"talky-mention-{in_thread}", retries=100)
    user.find(marker=f"talky-mention-{in_thread}").click()  # the large view, its thread open
    await user.should_see("look here", marker="talky-thread", retries=100)
    await user.should_see("Lighting notes", marker="talky-timeline", retries=60)
    # the large view marked PX read: one unread mention is left (T1's)
    await until(lambda: len(inbox.known_mentions) == 1, timeout=10)


async def test_copy_link_points_at_the_large_view(user: User, started):
    from tgzr.edge.nice_apps.talky.pages import message_url

    rt, side = started
    assert message_url("e1", "m1", "t1") == "/apps/talky/c/e1?m=m1&t=t1"
    assert message_url("e1") == "/apps/talky/c/e1"


def test_times_and_grouping():
    from datetime import UTC, datetime, timedelta

    from tgzr.edge.nice_apps.talky import views

    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    assert views.when_text(now - timedelta(seconds=20), now) == "just now"
    assert views.when_text(now - timedelta(minutes=5), now) == "5 min ago"
    assert views.when_text(now - timedelta(hours=3), now) == "3 h ago"
    assert "ago" not in views.when_text(now - timedelta(days=2), now)
    row = SimpleNamespace(author="a", posted_at=now)
    assert views.grouped(row, SimpleNamespace(author="a", posted_at=now - timedelta(seconds=30)))
    assert not views.grouped(row, SimpleNamespace(author="a", posted_at=now - timedelta(seconds=90)))
    assert not views.grouped(row, SimpleNamespace(author="b", posted_at=now - timedelta(seconds=5)))
    assert not views.grouped(row, None)


def test_drafts_are_kept_per_conversation_and_dropped_after_30_days(tmp_path):
    drafts.save(tmp_path, "e-1", "half a thought")
    assert drafts.load(tmp_path, "e-1") == "half a thought"
    assert drafts.load(tmp_path, "e-2") == ""
    drafts.clear(tmp_path, "e-1")
    assert drafts.load(tmp_path, "e-1") == ""
    drafts.save(tmp_path, "e-3", "old")
    path = tmp_path / "talky" / "drafts" / "e-3.json"
    path.write_text('{"text": "old", "saved": 0}', "utf-8")
    assert drafts.drop_old(tmp_path) == 1 and not path.exists()
    drafts.save(None, "e-4", "in memory")
    assert drafts.load(None, "e-4") == "in memory"
    assert drafts.load(tmp_path, "../x") == ""  # never outside the folder


def test_bodies_never_show_external_images():
    assert views.body_markdown("![pixel](https://tracker.example/p.gif) hi @here") == (
        "[pixel](https://tracker.example/p.gif) hi **@here**"
    )
    assert views.body_markdown("mail me@here.com") == "mail me@here.com"


async def test_authors_pictures_come_from_the_avatar_module(user: User, started):
    rt, side = started
    px = side.ids["PX"]
    side.org.commands.execute(
        side.bob_principal, "avatar.Avatar", "set_picture", {"picture": "https://id.example/bob.png"}
    )
    side.post(px, "With a face")
    await _talk_about(user, EntityRef(id=px, type="project", code="PX"))
    await user.should_see("With a face", retries=60)
    await user.should_see(marker="avatar-picture", retries=60)
    assert pictures[side.bob] == "https://id.example/bob.png"


async def test_the_conversation_tile_is_offered_in_the_title_menu(user: User, started):
    rt, side = started
    ref = ConversationRef(side.ids["PX"], side.ids["PX"])
    [(widget_id, info)] = app.widget_offers("talky.conversation", ref)
    assert widget_id == "widget:talky:conversation" and info.title == "Conversation"
    assert app.widget_offers("talky.message", ref) == []


def test_member_chips_show_the_presence_mode(monkeypatch):
    from tgzr.edge.nice_apps.talky import views

    modes = {"m-on": "online", "m-focus": "focused"}
    monkeypatch.setattr(views, "presence_of", lambda m: modes.get(m, "offline"))
    css = views.presence_css(["m-on", "m-focus", "m-off", 'evil"]{}'])
    assert '[data-mention="member:m-on"]::before{background:#43a047}' in css
    assert '[data-mention="member:m-focus"]::before{background:#ffa000}' in css
    assert "m-off" not in css  # grey: the default rule
    assert 'evil"' not in css  # a member id cannot break out of the rule


async def test_tag_suggestions_show_the_presence_of_members_only(monkeypatch):
    from types import SimpleNamespace

    from tgzr.edge.nice_apps.talky import view, views
    from tgzr.libs.nice.controls.mentions import Suggestion

    modes = {"m-on": "online", "m-focus": "focused"}
    monkeypatch.setattr(views, "presence_of", lambda m: modes.get(m, "offline"))

    async def base(trigger, text, group):
        people = [Suggestion("member", f"member:{m}", m) for m in ("m-on", "m-focus", "m-off")]
        return [*people, Suggestion("group", "group:layout", "layout")]

    conv = SimpleNamespace(info=SimpleNamespace(can_mention_here=True))
    found = await view.suggest_with_here(base, conv)("people", "", None)
    assert [(s.id, s.dot, s.dot_text) for s in found] == [
        ("here", "", ""),
        ("member:m-on", "#43a047", "Online"),
        ("member:m-focus", "#ffa000", "Focused"),
        ("member:m-off", "#9e9e9e", "Offline"),
        ("group:layout", "", ""),
    ]


async def test_an_attached_image_is_a_plain_img_with_a_size_cap(user: User, monkeypatch):
    """A plain <img> keeps its own size (ui.image, a q-img, is 0 wide in a row: not shown)."""
    sha = "ab" * 32
    monkeypatch.setitem(views._images, sha, "data:image/png;base64,iVBORw0KGgo=")

    @ui.page("/talky-image-test")
    def page() -> None:
        with ui.row():
            views.image(Attachment(sha256=sha, content_type="image/png", size=8))

    await user.open("/talky-image-test")
    await user.should_see(marker=f"talky-image-{sha[:12]}")

    def imgs():
        [holder] = user.find(marker=f"talky-image-{sha[:12]}").elements
        return [c for c in holder.descendants() if c.tag == "img"]

    await until(lambda: bool(imgs()), timeout=5)
    [img] = imgs()
    assert img.props["src"] == views._images[sha]
    assert {"max-w-64", "max-h-48"} <= set(img.classes)


def _with_an_image(org, side, tmp_path, monkeypatch) -> tuple[str, dict]:
    """The org stores files (a real local store); bob posts an image in PX. (message id, attachment)"""
    from tgzr.orgs.org.blobs import LocalBlobStore

    monkeypatch.setattr(org, "blobs", LocalBlobStore(tmp_path / "blobs", 5 * 1024 * 1024))
    px = side.ids["PX"]
    writer = org.blobs.begin()
    writer.write(b"\x89PNG original")
    ref = writer.commit("image/png")
    org.blob_links.link(ref.sha256, "talky.attachments", f"entity:{px}", "bob", ref.size, ref.content_type)
    for principal in (side.bob_principal, side.alice_principal):
        org.commands.execute(principal, "terms.Agreement", "agree", {"name": "uploaded_images", "version": 1})
    att = {"sha256": ref.sha256, "content_type": "image/png", "size": ref.size, "name": "plan.png"}
    return side.post(px, "the plan", attachments=[att]), att


def _found(user: User, marker: str) -> bool:
    try:
        return bool(user.find(marker=marker).elements)
    except AssertionError:  # find() insists on finding something
        return False


class _Preview:
    closed = False

    def close(self) -> None:
        self.closed = True


async def test_an_annotated_copy_is_posted_as_a_reply_or_in_the_thread(
    user: User, started, org, issuer, tmp_path, monkeypatch
):
    rt, side = started
    side.alice_principal = org.authenticator.authenticate(issuer.token(sub="alice"))
    original, _att = _with_an_image(org, side, tmp_path, monkeypatch)
    saves: dict = {}
    monkeypatch.setattr(views, "image", lambda a, **kw: saves.update({a.sha256: kw}))  # the preview is JS
    await _talk_about(user, EntityRef(id=side.ids["PX"], type="project", code="PX"))
    await until(lambda: bool(saves), timeout=10)
    [kw] = saves.values()
    assert kw["max_bytes"] == org.settings.max_blob_bytes and kw["save_annotated"] is not None

    async def post(caption: str, where: str, save=None, places=("reply", "thread")) -> dict:
        preview = _Preview()
        data = b"\x89PNG annotated: " + caption.encode()  # one blob per post
        await (save or kw["save_annotated"])(data, "image/png", "plan-annotated.png", preview)
        await user.should_see(marker="talky-annotated-dialog", retries=60)
        [toggle] = user.find(marker="talky-annotated-where").elements
        assert tuple(toggle.options) == places  # type: ignore[attr-defined]
        [box] = user.find(marker="talky-annotated-caption").elements
        box.area.set_value(caption)  # type: ignore[attr-defined]
        toggle.set_value(where)  # type: ignore[attr-defined]
        user.find(marker="talky-annotated-post").click()
        await until(lambda: preview.closed, timeout=10)
        await until(lambda: not _found(user, "talky-annotated-dialog"), timeout=10)  # posted, then deleted
        side.org.catch_up()
        rows = side.org.queries.run(side.bob_principal, "talky", "timeline", {"entity_id": side.ids["PX"]})
        thread = side.org.queries.run(
            side.bob_principal, "talky", "timeline", {"entity_id": side.ids["PX"], "thread_root": original}
        )
        [mine] = [r for r in [*rows, *thread] if r.body == caption]
        assert [a.name for a in mine.attachments] == ["plan-annotated.png"]
        assert side.org.blobs.open(mine.attachments[0].sha256) is not None
        return {"reply_to": mine.reply_to.id if mine.reply_to else None, "thread_root": mine.thread_root}

    assert await post("see the red line", "reply") == {"reply_to": original, "thread_root": None}
    assert await post("in the thread", "thread") == {"reply_to": None, "thread_root": original}
    # the thread opened; annotating an image inside it can only stay in it, as a reply there
    side.org.catch_up()
    in_thread = side.org.queries.run(
        side.bob_principal, "talky", "timeline", {"entity_id": side.ids["PX"], "thread_root": original}
    )
    [threaded] = [r for r in in_thread if r.body == "in the thread"]
    sha = threaded.attachments[0].sha256
    await until(lambda: sha in saves, timeout=10)
    assert await post("again", "thread", save=saves[sha]["save_annotated"], places=("thread",)) == {
        "reply_to": threaded.id,
        "thread_root": original,
    }


async def test_images_cannot_be_annotated_where_the_member_cannot_attach(
    user: User, started, org, issuer, tmp_path, monkeypatch
):
    rt, side = started
    side.alice_principal = org.authenticator.authenticate(issuer.token(sub="alice"))
    _with_an_image(org, side, tmp_path, monkeypatch)
    monkeypatch.setattr(org, "blobs", None)  # the store is turned off: images are off
    saves: dict = {}
    monkeypatch.setattr(views, "image", lambda a, **kw: saves.update({a.sha256: kw}))
    await _talk_about(user, EntityRef(id=side.ids["PX"], type="project", code="PX"))
    await until(lambda: bool(saves), timeout=10)
    assert [kw["save_annotated"] for kw in saves.values()] == [None]


def test_talk_about_this_is_in_the_entity_menu_of_any_app():
    assert entity_menu_elsewhere(app) == {"talky.talk_about"}
