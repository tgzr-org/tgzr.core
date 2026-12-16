"""The Talky app in the client's shell (NiceGUI's user simulation), against a live org with the
talky module: alice uses the client, bob acts from the org's side (V3-D76)."""

from __future__ import annotations

import time
from importlib.metadata import entry_points

import pytest
import tgzr.orgs.modules.talky.server
from nc_helpers import FakeAgent, client_runtime, until, wait_until
from nc_live import *  # noqa: F403 - the live org fixtures
from nicegui import ui
from nicegui.testing import User
from org_conftest import ISSUER
from tgzr.edge.nice_apps.talky import TalkyPlugin, drafts, views
from tgzr.edge.nice_apps.talky.app import State, app, state
from tgzr.edge.nice_client.actions import ActionBar
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP
from tgzr.edge.nice_client.ui import build_ui, prepare
from tgzr.orgs.org.auth import system_principal

A = system_principal("test")

# A host app standing in for any page that shows entities: its toolbar lists "Talk about…".
host = NiceApp("talkyhost", title="Host", client_api=">=3.6,<4")
entity_bar = host.action_context("entity", kind="toolbar", item=EntityRef, title="An entity")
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
    assert set(app.actions) >= {"talk_about", "reply", "thread", "react", "copy", "edit", "delete"}
    assert [h.stream_types for h in app.org_event_handlers] == [("talky.Message", "talky.Conversation")]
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
    for f in State.__dataclass_fields__:  # process-wide: not the last test's
        setattr(state, f, getattr(State(), f))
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
    await until(lambda: any(r.body == "First note on **PX**" for r in state.rows), timeout=10)
    await user.should_see("First note on", retries=60)
    assert state.info is not None and state.info.exists and state.me == side.alice


async def test_a_message_from_someone_else_shows_live_and_mentions_notify(user: User, started):
    rt, side = started
    px = side.ids["PX"]
    side.post(px, "Hello from bob")
    await _talk_about(user, EntityRef(id=px, type="project", code="PX"))
    await user.should_see("Hello from bob", retries=60)
    mid = side.post(px, f"Ping @[alice](member:{side.alice})")
    await until(lambda: any(r.id == mid for r in state.rows), timeout=10)  # the org event, no reload
    await until(lambda: mid in state.known_mentions, timeout=10)
    await user.should_see(marker=f"talky-message-{mid}", retries=60)


async def test_an_entity_without_one_shows_its_ancestor_and_can_start_its_own(user: User, started):
    rt, side = started
    px, t1 = side.ids["PX"], side.ids["T1"]
    side.post(px, "On the project")
    await _talk_about(user, EntityRef(id=t1, type="task", code="T1"))
    await user.should_see(marker="talky-ancestor", retries=60)
    await user.should_see("On the project", retries=60)
    user.find(marker="talky-start-own").click()
    await user.should_see(marker="talky-back-ancestor", retries=60)
    await _send(user, "Task notes")
    await until(lambda: state.info is not None and state.info.entity_id == t1 and state.info.exists, timeout=10)
    await until(lambda: [r.body for r in state.rows] == ["Task notes"], timeout=10)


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
    await until(lambda: any(r.id == root for r in state.rows), timeout=10)
    manager = app.context.manager
    from tgzr.edge.nice_apps.talky.views import ref

    row = next(r for r in state.rows if r.id == root)
    await run_action(manager, "talky.reply", context="talky.message", item=ref(row))
    assert state.reply_to is not None and state.reply_to.id == root
    await user.should_see(marker="talky-replying", retries=60)
    await _send(user, "Agreed")
    await until(lambda: any(r.reply_to and r.reply_to.id == root for r in state.rows), timeout=10)
    await user.should_see(marker="talky-quote", retries=60)

    await run_action(manager, "talky.thread", context="talky.message", item=ref(row))
    await user.should_see(marker="talky-thread", retries=60)
    await _send(user, "In the thread")
    await until(lambda: [r.body for r in state.thread_rows] == ["In the thread"], timeout=10)
    user.find(marker="talky-thread-back").click()
    await until(lambda: state.thread_root is None, timeout=5)
    await until(lambda: next(r for r in state.rows if r.id == root).thread_count == 1, timeout=10)

    from tgzr.edge.nice_apps.talky import panel

    await panel.toggle_reaction(next(r for r in state.rows if r.id == root), "👍")
    await until(lambda: next(r for r in state.rows if r.id == root).reactions == {"👍": [side.alice]}, timeout=10)

    mine = next(r for r in state.rows if r.body == "Agreed")
    assert ref(mine).mine
    import tgzr.edge.nice_apps.talky.actions as acts

    result = await acts._do(rt.session.c, acts.contract.delete, {}, aggregate_id=mine.id)
    assert result is None, result.notify_text if hasattr(result, "notify_text") else result
    await until(lambda: next(r for r in state.rows if r.id == mine.id).deleted, timeout=10)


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
