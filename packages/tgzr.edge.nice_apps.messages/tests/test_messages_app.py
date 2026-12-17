"""The Messages app in the client's shell (NiceGUI's user simulation), against a live org with
the messages module: alice uses the client, bob sends from the org's side (V3-D45)."""

from __future__ import annotations

from importlib.metadata import entry_points

import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.messages.server
import tgzr.orgs.modules.tasks.server
from nc_helpers import FakeAgent, client_runtime, until, wait_projection, wait_until
from nc_live import *  # noqa: F403 - the live org fixtures
from nicegui import run
from nicegui.testing import User
from org_conftest import ISSUER
from tgzr.edge.nice_apps.messages import MessagesPlugin
from tgzr.edge.nice_apps.messages.app import app, save_preferences, preferences, state
from tgzr.edge.nice_apps.messages.model import CategoryStyle, Preferences
from tgzr.edge.nice_apps.messages.service import DefaultMessageService, MessageService
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP
from tgzr.edge.nice_client.ui import build_ui, prepare
from tgzr.orgs.modules.messages import contract
from tgzr.orgs.modules.messages.server import Delivery

URL = "/apps/messages"


@pytest.fixture
def first_party_modules():
    return [
        tgzr.orgs.modules.directory.server.module,
        tgzr.orgs.modules.tasks.server.module,
        tgzr.orgs.modules.messages.server.module,
    ]


def test_the_entry_point_is_declared():
    [ep] = [e for e in entry_points(group=ENTRY_POINT_GROUP) if e.name == "messages"]
    assert ep.load() is MessagesPlugin
    assert MessagesPlugin().get_app() is app
    assert list(app.pages) == ["/", "/outbox", "/preferences"] and app.documents == {"preferences": preferences}
    assert list(app.widgets) == ["unread"] and len(app.right_panel_handlers) == 1
    assert len(app.header_handlers) == 1  # the categories' counts the user put in the header
    [provision] = app.provisions
    assert (provision.contract, provision.implementation) == (MessageService, DefaultMessageService)
    assert [h.stream_types for h in app.org_event_handlers] == [("messages.Delivery",)]


class Org:
    """The org side: members' ids, bob's sends, waiting for the fan-out."""

    def __init__(self, org) -> None:
        self.org = org
        self.entities: dict[str, str] = {}  # code -> id, the seeded PX, T1, T2
        self.alice = org.member_book.by_identity(ISSUER, "alice").id
        self.bob = org.member_book.by_identity(ISSUER, "bob").id

    def send(self, sender, to: list[str], subject: str, body: str = "", **kw) -> str:
        res = self.org.commands.execute(
            sender, "messages.Message", "send", {"to": to, "subject": subject, "body": body, **kw}
        )
        return res.aggregate_id

    def delivery(self, message_id: str, member: str) -> str:
        return str(Delivery.create_id(message_id, member))


@pytest.fixture
def started(nc_live, org, issuer):
    url, ids = nc_live
    org.seed_access()  # every member is a member of org:self: they may read and send
    rt = client_runtime(url, issuer.token(sub="alice"), plugins=[app], agent=FakeAgent())
    prepare(rt)
    build_ui(rt)
    state.counts = contract.UnreadCounts(total=0, by_category={})  # process-wide: not the last test's
    assert rt.session is not None and rt.session.signed_in()  # starts the stream
    wait_until(lambda: rt.document_push is not None and rt.document_push.connected)  # the org events
    side = Org(org)
    side.entities = ids
    bob = org.authenticator.authenticate(issuer.token(sub="bob"))
    yield rt, side, bob
    if rt.document_push is not None:
        rt.document_push.stop()
    if rt.document_sync is not None:
        rt.document_sync.cancel()


@pytest.fixture
def default_preferences():
    yield
    save_preferences(**Preferences().model_dump(by_alias=True))


async def test_a_new_message_shows_live_and_is_read_filed_archived(user: User, started, default_preferences):
    rt, side, bob = started
    await user.open(URL)
    await user.should_see(marker="messages-empty", retries=60)

    mid = side.send(bob, [f"member:{side.alice}"], "Dailies", "See #[PX](entity:x) **now**", tags=["review"])
    did = side.delivery(mid, side.alice)
    await until(lambda: state.counts.total == 1, timeout=10)  # the org event, no reload
    await user.should_see(marker=f"messages-row-{did}", retries=60)
    await user.should_see(marker="messages-unread-dot", retries=60)

    user.find(marker=f"messages-row-{did}").click()  # opening it marks it read
    await user.should_see("Dailies", marker="messages-view-subject", retries=60)
    await user.should_see("From bob", marker="messages-view-from", retries=60)
    await user.should_see(marker="messages-tag-review", retries=60)
    await until(lambda: state.counts.total == 0, timeout=10)
    await user.should_not_see(marker="messages-unread-dot", retries=60)

    user.find(marker="messages-mark-unread").click()
    await until(lambda: state.counts.total == 1, timeout=10)
    await user.should_see(marker="messages-mark-read", retries=60)

    user.find(marker="messages-file-new").click()  # Category > New category...
    await user.should_see(marker="messages-new-category", retries=60)
    user.find(marker="messages-new-category").type("todo")
    user.find(marker="messages-new-category-ok").click()
    await until(lambda: state.counts.by_category == {"todo": 1}, timeout=10)
    await user.should_see("todo", marker="messages-view-category", retries=60)

    user.find(marker="messages-group").click()  # By category: a saved setting
    await user.should_see(marker="messages-group-todo", retries=60)
    assert preferences.load().group_by_category

    user.find(marker="messages-archive").click()  # archived: no longer unread, hidden
    await until(lambda: state.counts.total == 0, timeout=10)
    await user.should_not_see(marker=f"messages-row-{did}", retries=60)
    user.find(marker="messages-show-archived").click()
    await user.should_see(marker=f"messages-row-{did}", retries=60)


async def test_search_box_and_unread_only(user: User, started):
    rt, side, bob = started
    notes = side.delivery(side.send(bob, [f"member:{side.alice}"], "Layout notes", "the camera moves"), side.alice)
    lunch = side.delivery(side.send(bob, [f"member:{side.alice}"], "Lunch", "pizza"), side.alice)
    await until(lambda: state.counts.total == 2, timeout=10)
    await user.open(URL)
    await user.should_see(marker=f"messages-row-{lunch}", retries=60)
    user.find(marker="messages-search").type("camera")
    await user.should_see(marker=f"messages-row-{notes}", retries=60)
    await user.should_not_see(marker=f"messages-row-{lunch}", retries=60)
    user.find(marker="messages-search").clear()
    await user.should_see(marker=f"messages-row-{lunch}", retries=60)
    # read elsewhere (another machine): the page follows the org's event
    await run.io_bound(lambda: rt.session.c(contract.mark_read, {}, aggregate_id=lunch))
    await until(lambda: state.counts.total == 1, timeout=10)
    user.find(marker="messages-unread-only").click()
    await user.should_not_see(marker=f"messages-row-{lunch}", retries=60)
    await user.should_see(marker=f"messages-row-{notes}", retries=60)


async def test_the_service_sends_and_the_outbox_shows_receipts(user: User, started):
    rt, side, bob = started
    service = rt.apps.service(MessageService)
    mid = await run.io_bound(service.send, [f"member:{side.bob}"], "Render done", "SH010 is rendered")
    await until(lambda: side.org.queries.run(bob, "messages", "inbox", {}) != [], timeout=10)  # the fan-out
    await user.open(URL + "/outbox")
    await user.should_see(marker=f"messages-sent-{mid}", retries=60)
    user.find(marker=f"messages-sent-{mid}").click()
    await user.should_see("Read by 0 of 1", marker="messages-receipts", retries=60)

    res = side.org.commands.execute(bob, "messages.Delivery", "mark_read", {}, side.delivery(mid, side.bob))
    wait_projection(side.org, "messages.mailboxes", res.position)
    await user.open(URL + "/outbox")
    await user.should_see(marker=f"messages-sent-{mid}", retries=60)
    user.find(marker=f"messages-sent-{mid}").click()
    await user.should_see("Read by 1 of 1", marker="messages-receipts", retries=60)


async def test_unread_widget_by_category_and_preferences_styles(user: User, started, default_preferences):
    from nicegui import ui

    rt, side, bob = started
    mid = side.send(bob, [f"member:{side.alice}"], "One")
    side.send(bob, [f"member:{side.alice}"], "Two")
    await until(lambda: state.counts.total == 2, timeout=10)
    await run.io_bound(
        rt.session.c,
        contract.set_category,
        {"category": "work"},
        aggregate_id=side.delivery(mid, side.alice),
    )
    await until(lambda: state.counts.by_category.get("work") == 1, timeout=10)
    save_preferences(categories={"work": CategoryStyle(icon="work", color="#ff8800").model_dump()})

    @ui.page("/widgets")
    def widgets() -> None:
        with ui.element().mark("all"):
            app.render_widget(app.widget_id("unread"))
        with ui.element().mark("work"):
            app.render_widget(app.widget_id("unread"), category="work")

    await user.open("/widgets")
    await user.should_see(marker="messages-unread-count", retries=60)

    def count(container: str) -> str:
        [root] = user.find(marker=container).elements
        [label] = [e for e in root.descendants() if "messages-unread-count" in e._markers]
        return label.text  # type: ignore[attr-defined]

    assert (count("all"), count("work")) == ("2", "1")

    await user.open(URL + "/preferences")
    await user.should_see(marker="messages-style-work", retries=60)
    await user.should_see(marker="messages-preferences-form", retries=60)
    # the mini inbox's search: collapsed until opened
    [mini] = [e for e in user.find(kind=ui.expansion).elements if "messages-preferences-mini-inbox" in e.classes]
    assert mini.value is False  # type: ignore[attr-defined]


async def test_mini_inbox_shows_the_saved_search(user: User, started, default_preferences):
    rt, side, bob = started
    side.send(bob, [f"member:{side.alice}"], "Urgent fix", tags=["urgent"])
    side.send(bob, [f"member:{side.alice}"], "Later")
    await until(lambda: state.counts.total == 2, timeout=10)
    save_preferences(mini_inbox=contract.MessageFilter(tags=["urgent"]).model_dump(by_alias=True))
    await user.open(URL + "/preferences")  # any page: the right drawer has the mini inbox
    await user.should_see(marker="messages-mini", retries=60)
    await user.should_see("Urgent fix", retries=60)
    await user.should_not_see("Later", retries=60)


async def test_reply_opens_compose_prefilled_and_sends(user: User, started):
    rt, side, bob = started
    mid = side.send(bob, [f"member:{side.alice}"], "Dailies")
    did = side.delivery(mid, side.alice)
    await until(lambda: state.counts.total == 1, timeout=10)
    await user.open(URL)
    await user.should_see(marker=f"messages-row-{did}", retries=60)
    user.find(marker=f"messages-row-{did}").click()
    await user.should_see(marker="messages-reply", retries=60)
    user.find(marker="messages-reply").click()
    await user.should_see(marker="messages-compose", retries=60)
    [to] = user.find(marker="messages-compose-to").elements
    assert to.value == [f"member:{side.bob}"]  # type: ignore[attr-defined]
    [subject] = user.find(marker="messages-compose-subject").elements
    assert subject.value == "Re: Dailies"  # type: ignore[attr-defined]
    await user.should_see(marker="messages-compose-body", retries=60)
    user.find(marker="messages-compose-send").click()
    await user.should_not_see(marker="messages-compose", retries=60)

    def replied() -> list:
        return side.org.queries.run(bob, "messages", "inbox", {})

    await until(lambda: replied() != [], timeout=10)
    [r] = replied()
    assert (r.subject, r.in_reply_to, r.sender) == ("Re: Dailies", mid, side.alice)


async def test_the_service_compose_shows_names_not_ids(user: User, started):
    """Another app opens the dialog with ids: the chips show the member's name and the
    entity's path."""
    from nicegui import background_tasks

    rt, side, _bob = started
    await user.open(URL)
    await user.should_see(marker="messages-inbox", retries=60)
    service = rt.apps.service(MessageService)

    async def from_another_app() -> None:  # as from a click: in the page's slot
        with user.client.layout:
            await service.compose(to=[f"member:{side.bob}"], subject="Notes", entity_id=side.entities["T1"])

    background_tasks.create(from_another_app())
    await user.should_see(marker="messages-compose", retries=60)
    [to] = user.find(marker="messages-compose-to").elements
    assert to.value == [f"member:{side.bob}"] and to.options == {f"member:{side.bob}": "bob"}  # type: ignore[attr-defined]
    [about] = user.find(marker="messages-compose-entity").elements
    assert about.options == {f"entity:{side.entities['T1']}": "PX / T1"}  # type: ignore[attr-defined]


def header_count(user: User) -> str:
    [label] = user.find(marker="messages-header-count-work").elements
    return label.text  # type: ignore[attr-defined]


async def test_a_categorys_unread_count_in_the_header(user: User, started, default_preferences):
    """Preferences > Header on a category: its count in the header on every page, live; a click
    opens the inbox on that category."""
    rt, side, bob = started
    work = side.delivery(side.send(bob, [f"member:{side.alice}"], "Work item"), side.alice)
    other = side.delivery(side.send(bob, [f"member:{side.alice}"], "Other"), side.alice)
    await until(lambda: state.counts.total == 2, timeout=10)
    await run.io_bound(lambda: rt.session.c(contract.set_category, {"category": "work"}, aggregate_id=work))
    await until(lambda: state.counts.by_category.get("work") == 1, timeout=10)

    await user.open(URL + "/preferences")
    await user.should_see(marker="messages-style-header-work", retries=60)
    await user.should_not_see(marker="messages-header-work", retries=60)
    user.find(marker="messages-style-header-work").click()  # saved at once
    await until(lambda: preferences.load().categories["work"].in_header, timeout=5)
    await user.should_see(marker="messages-header-work", retries=60)  # no reload
    assert header_count(user) == "1"

    third = side.delivery(side.send(bob, [f"member:{side.alice}"], "More work"), side.alice)
    await until(lambda: state.counts.total == 3, timeout=10)
    await run.io_bound(lambda: rt.session.c(contract.set_category, {"category": "work"}, aggregate_id=third))
    await until(lambda: header_count(user) == "2", timeout=10)  # live

    user.find(marker="messages-header-work").click()
    await user.should_see(marker=f"messages-row-{work}", retries=60)
    await user.should_see(marker=f"messages-row-{third}", retries=60)
    await user.should_not_see(marker=f"messages-row-{other}", retries=60)
    await user.should_see(marker="messages-filter", retries=60)  # "Searching: in work", with Clear


async def test_the_message_s_entity_is_a_dropdown_with_its_actions(user: User, started):
    """The entity a message is about: its type's icon and path, the messages.entity actions in
    its menu."""
    from tgzr.edge.nice_client.actions import ActionMenu

    _rt, side, bob = started
    mid = side.send(bob, [f"member:{side.alice}"], "Notes", entity_id=side.entities["T1"])
    did = side.delivery(mid, side.alice)
    await until(lambda: state.counts.total == 1, timeout=10)
    await user.open(f"{URL}/?selected={did}")
    await user.should_see(marker="messages-entity", retries=60)
    [button] = user.find(marker="messages-entity").elements
    await until(lambda: button.text == "PX / T1", timeout=10)  # the id until the org answered
    assert button.props.get("color") != "warning" and button.props["icon"]
    assert any(isinstance(e, ActionMenu) for e in button.descendants())
