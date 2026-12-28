"""The Wishes app in the client's shell, against a live org that is its own points org: bob uses
the client, the org's admin and alice act from the org's side (V3-D89)."""

from __future__ import annotations

import sys
from importlib.metadata import entry_points
from types import SimpleNamespace

import pytest
import tgzr.orgs.modules.boosts.server as boosts_server
import tgzr.orgs.modules.points.server as points_server
import tgzr.orgs.modules.points_client.server as client_server
import tgzr.orgs.modules.status.server as status_server
import tgzr.orgs.modules.talky.server as talky_server
import tgzr.orgs.modules.wishes.server as wishes_server
from nc_helpers import FakeAgent, client_runtime, until, wait_until
from nc_live import *  # noqa: F403 - the live org fixtures
from nicegui import run
from nicegui.testing import User
from org_conftest import ISSUER, grant, make_org_settings
from tgzr.edge.nice_apps.points.app import State as PointsState
from tgzr.edge.nice_apps.points.app import app as points_nice_app
from tgzr.edge.nice_apps.points.app import state as points_state
from tgzr.edge.nice_apps.talky.app import app as talky_app
from tgzr.edge.nice_apps.wishes import WishesPlugin
from tgzr.edge.nice_apps.wishes.app import app, similar
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP
from tgzr.edge.nice_client.ui import build_ui, prepare
from tgzr.orgs.org.auth import system_principal

wishes_app = sys.modules["tgzr.edge.nice_apps.wishes.app"]  # the package's `app` is the NiceApp
A = system_principal("test")
HERE = "https://here.test"


@pytest.fixture
def first_party_modules():
    return [
        points_server.module,
        boosts_server.module,
        client_server.module,
        status_server.module,
        talky_server.module,
        wishes_server.module,
    ]


@pytest.fixture
def org_settings(config, tmp_path):
    return make_org_settings(config, tmp_path, public_url=HERE)


class Side:
    """The org side: the admin's and alice's commands."""

    def __init__(self, org, issuer) -> None:
        self.org = org
        self.alice = org.authenticator.authenticate(issuer.token(sub="alice"))
        self.bob = org.authenticator.authenticate(issuer.token(sub="bob"))

    def do(self, principal, command: str, payload: dict, aggregate_id: str | None = None) -> str:
        topic, name = command.rsplit(".", 1)
        done = self.org.commands.execute(principal, topic, name, payload, aggregate_id)
        self.settle()
        return done.aggregate_id

    def settle(self) -> None:
        wait_until(lambda: all(s["lag"] == 0 for s in self.org.followers.status().values()), timeout=10)

    def points_org(self) -> None:
        self.do(
            A, "settings.Value.set", {"entity_id": None, "key": "points_client.points_org", "values": {"url": HERE}}
        )

    def admin(self, sub: str) -> None:
        grant(self.org, f"org:self#admin@user:{ISSUER}|{sub}")
        self.settle()

    def open(self, title: str = "Our wishes") -> str:
        self.points_org()
        code = title.lower().replace(" ", "-")
        group = self.group()
        entity = {"type": "wishlist", "code": code, "name": title, "parent_id": group}
        entity = self.do(A, "entities.Entity.create", entity)
        grant(self.org, f"entity:{entity}#contributor@org:self#member")
        self.settle()
        return entity

    def group(self) -> str:
        """The org's group of wishlists, created with the first one."""
        found = self.org.queries.run(A, "entities", "children", {"parent_id": None, "type": "wishlists"})
        group = {"type": "wishlists", "code": "wishlists", "name": "Wishlists"}
        return found[0].id if found else self.do(A, "entities.Entity.create", group)

    def lists(self, principal) -> dict:
        return {w.title: w for w in self.q(principal, "wishlists").lists}

    def wish(self, title: str, principal=None, accept: bool = True, wishlist: str | None = None) -> str:
        who = principal or self.alice
        wishlist = wishlist or next(iter(self.lists(who).values())).id
        wid = self.do(who, "wishes.Wish.propose", {"wishlist": wishlist, "title": title, "body": "Please"})
        wait_until(lambda: self.q(self.alice, "get", id=wid).entity_id, timeout=10)
        self.settle()
        if accept:
            self.status(wid, "accepted")
        return wid

    def status(self, wid: str, status: str, reason: str = "") -> None:
        self.do(self.alice, "wishes.Wish.set_status", {"status": status, "reason": reason}, wid)
        wait_until(lambda: self.q(self.alice, "get", id=wid).status == status, timeout=10)
        self.settle()

    def q(self, principal, name: str, **params):
        return self.org.queries.run(principal, "wishes", name, params)

    def trust(self, amount: int) -> None:
        self.do(A, "points.Wallet.grant", {"kind": "trust", "amount": amount, "to": f"{ISSUER}|bob"})


@pytest.fixture
def started(nc_live, org, issuer):
    url, _ids = nc_live
    for name, value in vars(PointsState()).items():
        setattr(points_state, name, value)
    for name, value in vars(wishes_app.State()).items():
        setattr(wishes_app.state, name, value)
    side = Side(org, issuer)
    rt = client_runtime(url, issuer.token(sub="bob"), plugins=[points_nice_app, talky_app, app], agent=FakeAgent())
    prepare(rt)
    build_ui(rt)
    assert rt.session is not None and rt.session.signed_in()
    wait_until(lambda: rt.document_push is not None and rt.document_push.connected)
    yield rt, side
    if rt.live is not None:
        rt.live.stop()
    rt.document_push.stop()
    if rt.document_sync is not None:
        rt.document_sync.cancel()


def element(user: User, marker: str):
    [found] = user.find(marker=marker).elements
    return found


def test_the_entry_point_is_declared():
    [ep] = [e for e in entry_points(group=ENTRY_POINT_GROUP) if e.name == "wishes"]
    assert ep.load() is WishesPlugin and WishesPlugin().get_app() is app
    assert list(app.pages) == ["/", "/w/{wish_id}", "/moderation"] and list(app.widgets) == ["top"]


def test_similar_wishes():
    def row(i, title, body=""):
        return SimpleNamespace(id=i, title=title, body=body)

    rows = [row(1, "A QR code generator"), row(2, "Weather"), row(3, "Bills", "scan a code with the camera")]
    assert [w.id for w in similar("Generate a qr CODE from text", rows)] == [1]
    assert similar("QR", rows) == [] and similar("", rows) == []


async def test_without_a_points_org_the_app_does_not_open(user: User, started):
    await user.open("/apps/wishes")
    await user.should_see(marker="wishes-no-points-org", retries=60)
    await user.should_see("needs to connect to a points org", retries=20)
    await user.should_not_see(marker="wishes-create")


async def test_an_admin_creates_the_wishlist_and_members_can_discuss(user: User, started):
    _rt, side = started
    side.points_org()
    await user.open("/apps/wishes")
    await user.should_see(marker="wishes-none", retries=60)
    side.admin("bob")
    await user.open("/apps/wishes")
    await user.should_see(marker="wishes-create", retries=60)
    user.find(marker="wishes-create-send").click()
    await user.should_see(marker="wishes-create-name", retries=60)
    user.find(marker="wishes-create-dialog-send").click()
    await user.should_see(marker="wishes-list", retries=150)
    assert list(side.lists(side.bob)) == ["Wishes"]
    side.settle()
    group = side.group()
    assert side.org.queries.run(A, "entities", "get", {"id": side.lists(side.bob)["Wishes"].id}).parent_id == group
    wid = side.wish("Dark mode")
    entity = side.q(side.alice, "get", id=wid).entity_id
    from org_conftest import add_member

    add_member(side.org, "cleo", "member")
    from tgzr.orgs.org.auth import Principal

    cleo = Principal(issuer=ISSUER, subject="cleo", app="x")
    side.do(cleo, "talky.Message.post", {"entity_id": entity, "body": "Yes!"})


async def test_proposing_shows_the_wishes_that_look_the_same(user: User, started):
    _rt, side = started
    side.open()
    old = side.wish("A QR code generator")
    await user.open("/apps/wishes")
    await user.should_see(marker=f"wishes-row-{old}", retries=60)
    user.find(marker="wishes-new").click()
    await user.should_see(marker="wishes-title", retries=60)
    element(user, "wishes-title").set_value("Generator of QR code")
    await user.should_see(marker=f"wishes-similar-{old}", retries=20)
    element(user, "wishes-title").set_value("No")
    user.find(marker="wishes-write-send").click()
    await user.should_see("3 characters", retries=60)  # the org's refusal, in the dialog
    element(user, "wishes-title").set_value("Bill split")
    element(user, "wishes-body").set_value("Who owes **what**")
    element(user, "wishes-preview").set_value(True)
    assert element(user, "wishes-body-preview").content == "Who owes **what**"
    user.find(marker="wishes-write-send").click()
    await user.should_see(marker="wishes-page-title", retries=100)
    await user.should_not_see(marker="wishes-moderation-open")
    assert not element(user, "wishes-upvote").enabled
    [new] = [w for w in side.q(side.bob, "list") if w.title == "Bill split"]
    assert new.mine and new.waiting
    await until(lambda: side.q(side.bob, "get", id=new.id).status == "proposed", timeout=10)  # with its entity


async def test_an_upvote_spends_trust_and_moves_the_wish_up(user: User, started):
    _rt, side = started
    side.open()
    first, second = side.wish("Weather"), side.wish("Date poll")
    side.trust(50)
    await user.open(f"/apps/wishes/w/{first}")
    await user.should_see(marker="wishes-upvote", retries=60)
    await user.should_see(marker="action-talky.talk_about", retries=100)  # its conversation
    user.find(marker="wishes-upvote").click()
    await user.should_see(marker="points-pay-dialog", retries=60)
    element(user, "points-pay-amount").set_value(30)
    user.find(marker="points-pay-send").click()
    await until(lambda: side.q(side.bob, "get", id=first).trust == 30, timeout=10)
    await user.should_see("Thank you, your trust counts.", retries=60)
    await user.should_see("30 trust from 1 person, 30 of it yours.", retries=60)  # the page follows
    await user.should_see("Trusted by")
    assert len(user.find(marker="wishes-vote").elements) == 1
    paid = await run.io_bound(wishes_app._what_was_paid, [v.id for v in side.q(side.bob, "votes", wish_id=first).votes])
    assert [(p.title, p.url) for p in paid.values()] == [("Weather", f"/apps/wishes/w/{first}")]
    assert [w.id for w in side.q(side.bob, "list")] == [first, second]
    # The widget shows the ones the user trusted in the color of trust, as the list does.
    await user.open("/apps/wishes")
    await user.should_see(marker=f"wishes-row-{first}", retries=60)
    with user.client.content:
        app.context.manager.render_widget("widget:wishes:top")
    await user.should_see(marker=f"wishes-top-trust-{second}", retries=60)
    colors = [element(user, f"wishes-top-trust-{w}").style.get("color") for w in (first, second)]
    assert colors == ["var(--points-ink-trust)", None]


async def test_a_vote_paid_and_never_confirmed_counts_at_the_next_connection(user: User, started):
    _rt, side = started
    side.open()
    wid = side.wish("Weather")
    side.trust(50)
    vote = side.do(side.bob, "wishes.Vote.prepare", {"wish_id": wid, "amount": 20})
    unpaid = side.do(side.bob, "wishes.Vote.prepare", {"wish_id": wid, "amount": 10})
    pay = {"kind": "trust", "amount": 20, "org": HERE, "app": "wishes", "reference": vote}
    side.do(side.bob, "points.Wallet.spend", pay)
    await user.open("/apps/wishes")
    await until(lambda: side.q(side.bob, "get", id=wid).trust == 20, timeout=10)
    assert [v.id for v in side.q(side.bob, "pending_votes")] == [unpaid]


async def test_the_history_of_votes_and_the_names_in_the_list(user: User, started):
    _rt, side = started
    side.open()
    wid = side.wish("Weather")
    pages = sys.modules["tgzr.edge.nice_apps.wishes.pages"]
    side.trust(500)
    for _ in range(pages.Votes.PAGE + 2):
        vote = side.do(side.bob, "wishes.Vote.prepare", {"wish_id": wid, "amount": 10})
        side.do(side.bob, "points.Wallet.spend", {"kind": "trust", "amount": 10, "org": HERE, "app": "wishes", "reference": vote})  # fmt: skip  # noqa: E501
    await user.open(f"/apps/wishes/w/{wid}")  # paid, confirmed at the connection
    await user.should_see(marker="wishes-votes-older", retries=100)
    assert len(user.find(marker="wishes-vote").elements) == pages.Votes.PAGE
    user.find(marker="wishes-votes-older").click()
    await until(lambda: len(user.find(marker="wishes-vote").elements) == pages.Votes.PAGE + 2, timeout=10)
    await user.open("/apps/wishes")
    await user.should_see(marker=f"wishes-people-{wid}", retries=60)
    await user.should_see("1 person")
    assert side.q(side.bob, "get", id=wid).supporters == ["bob"]


async def test_moderation_from_its_page_and_the_news(user: User, started, monkeypatch):
    _rt, side = started
    side.open()
    said = []
    window = SimpleNamespace(notify=lambda *a, **k: said.append(a))
    monkeypatch.setattr(wishes_app, "host", SimpleNamespace(get=lambda: window))
    mine = side.wish("Media controls", side.bob, accept=False)
    other = side.wish("Weather")
    await user.open(f"/apps/wishes/w/{mine}")
    await user.should_see(marker="wishes-edit", retries=60)
    await user.open("/apps/wishes/moderation")
    await user.should_see(marker="wishes-not-moderator", retries=60)
    await user.open(f"/apps/wishes/w/{mine}")
    await user.should_see(marker="wishes-edit", retries=60)
    side.status(mine, "declined", "The system has them")
    await until(lambda: said == [("Media controls", "Declined: The system has them")], timeout=10)
    await user.should_see("The system has them", retries=60)
    side.status(other, "planned")  # neither proposed nor upvoted by bob
    side.admin("bob")
    new = side.wish("A new idea", accept=False)
    await user.open("/apps/wishes")
    await user.should_see(marker="nav-wishes/moderation", retries=60)  # in the left drawer too
    await user.should_see(marker="wishes-moderation-count", retries=60)
    assert element(user, "wishes-moderation-count").text == "1"
    user.find(marker="wishes-moderation-open").click()
    await user.should_see(marker=f"wishes-status-{new}", retries=60)  # the proposed ones first
    await user.should_not_see(marker=f"wishes-status-{mine}")
    element(user, f"wishes-status-{new}").set_value("planned")  # at once, from the table
    await until(lambda: side.q(side.bob, "get", id=new).status == "planned", timeout=10)
    await user.should_see(marker="wishes-moderation-empty", retries=60)

    element(user, "wishes-moderation-show").set_value("all")
    await user.should_see(marker=f"wishes-status-{other}", retries=60)
    element(user, f"wishes-status-{other}").set_value("declined")  # only with a reason
    await user.should_see(marker="wishes-reason", retries=60)
    user.find("Cancel").click()
    await until(lambda: element(user, f"wishes-status-{other}").value == "planned", timeout=10)
    assert side.q(side.bob, "get", id=other).status == "planned"
    user.find(marker=f"wishes-reason-{mine}").click()
    await user.should_see(marker="wishes-status", retries=60)
    element(user, "wishes-status").set_value("accepted")
    element(user, "wishes-reason").set_value("After all")
    user.find(marker="wishes-moderate-send").click()
    await until(lambda: side.q(side.bob, "get", id=mine).status == "accepted", timeout=10)
    await user.should_see("After all", retries=60)
    user.find(marker=f"wishes-merge-{mine}").click()
    await user.should_see(marker="wishes-kept", retries=60)
    element(user, "wishes-kept").set_value(other)
    user.find(marker="wishes-merge-send").click()
    await until(lambda: side.q(side.bob, "get", id=mine).merged_into == other, timeout=10)
    await user.should_not_see(marker=f"wishes-status-{mine}", retries=60)
    assert len(said) == 1  # not one's own changes, not other people's wishes


async def test_votes_pause_when_the_points_org_does_not_answer(user: User, started, monkeypatch):
    _rt, side = started
    side.open()
    wid = side.wish("Weather")
    status = await run.io_bound(wishes_app.points_status)
    gone = status.model_copy(update={"state": "unreachable", "message": "Try again later."})
    monkeypatch.setattr(sys.modules["tgzr.edge.nice_apps.wishes.pages"], "points_status", lambda: gone)
    await user.open("/apps/wishes")
    await user.should_see(marker="wishes-paused", retries=60)
    await user.should_see("Weather", retries=60)
    await user.open(f"/apps/wishes/w/{wid}")
    await user.should_see(marker="wishes-upvote", retries=60)
    assert not element(user, "wishes-upvote").enabled


async def test_several_wishlists(user: User, started):
    _rt, side = started
    first, second = side.open(), side.open("Tools")
    side.do(
        A, "settings.Value.set", {"entity_id": second, "key": "status.scheme", "values": {"by_type": {"wish": "basic"}}}
    )
    weather, hammer = side.wish("Weather", wishlist=first), side.wish("Hammer", accept=False, wishlist=second)
    await user.open("/apps/wishes")  # all of them, each wish with its list
    await user.should_see(marker=f"wishes-list-of-{weather}", retries=60)
    assert element(user, f"wishes-list-of-{hammer}").text == "Tools"
    await user.should_not_see(marker="wishes-new-list")  # not an admin
    element(user, "wishes-choose-list").set_value(second)
    await user.should_not_see(marker=f"wishes-row-{weather}", retries=60)
    await user.should_see(marker=f"wishes-row-{hammer}", retries=60)
    assert "todo" in element(user, "wishes-show").options and "declined" not in element(user, "wishes-show").options
    await user.open("/apps/wishes")  # kept
    await user.should_see(marker=f"wishes-row-{hammer}", retries=60)
    await user.should_not_see(marker=f"wishes-row-{weather}")

    element(user, "wishes-choose-list").set_value("")
    await user.should_see(marker=f"wishes-row-{weather}", retries=60)
    user.find(marker="wishes-new").click()
    await user.should_see(marker="wishes-into", retries=60)
    element(user, "wishes-title").set_value("A saw")
    user.find(marker="wishes-write-send").click()
    await user.should_see("Choose the wishlist.", retries=60)
    element(user, "wishes-into").set_value(second)
    user.find(marker="wishes-write-send").click()
    await user.should_see(marker="wishes-page-title", retries=100)
    [saw] = [w for w in side.q(side.bob, "list") if w.title == "A saw"]
    assert saw.wishlist_title == "Tools"

    side.admin("bob")
    await user.open("/apps/wishes/moderation")
    await user.should_see(marker=f"wishes-status-{hammer}", retries=60)
    assert "cancel" in element(user, f"wishes-status-{hammer}").options
    element(user, "wishes-moderation-list").set_value(first)
    await user.should_see(marker="wishes-moderation-empty", retries=60)
    await user.open("/apps/wishes")
    await user.should_see(marker="wishes-new-list", retries=60)
    # The second list goes in the same group; with two groups, the user chooses.
    group = side.group()
    other = side.do(A, "entities.Entity.create", {"type": "wishlists", "code": "other", "name": "Other lists"})
    await user.open("/apps/wishes")
    await user.should_see(marker="wishes-new-list", retries=60)
    user.find(marker="wishes-new-list").click()
    await user.should_see(marker="wishes-create-group", retries=60)
    element(user, "wishes-create-name").set_value("Ideas")
    user.find(marker="wishes-create-dialog-send").click()
    await user.should_see("Choose where to create it.", retries=60)
    assert set(element(user, "wishes-create-group").options) == {group, other}
    element(user, "wishes-create-group").set_value(other)
    user.find(marker="wishes-create-dialog-send").click()
    await until(lambda: "Ideas" in side.lists(side.alice), timeout=10)  # and every member may read it
    entity = side.org.queries.run(A, "entities", "get", {"id": side.lists(side.alice)["Ideas"].id})
    assert entity.parent_id == other


async def test_an_editor_of_the_group_creates_lists(user: User, started):
    _rt, side = started
    side.open()
    grant(side.org, f"entity:{side.group()}#editor@user:{ISSUER}|bob")
    side.settle()
    await user.open("/apps/wishes")
    await user.should_see(marker="wishes-new-list", retries=60)
    user.find(marker="wishes-new-list").click()
    await user.should_see(marker="wishes-create-name", retries=60)
    await user.should_not_see(marker="wishes-create-group")
    await user.should_not_see(marker="wishes-create-everyone")  # only its managers give access
    element(user, "wishes-create-name").set_value("Ideas")
    user.find(marker="wishes-create-dialog-send").click()
    await until(lambda: "Ideas" in side.lists(side.bob), timeout=10)
    from org_conftest import add_member
    from tgzr.orgs.org.auth import Principal

    add_member(side.org, "cleo", "member")
    side.settle()
    assert list(side.lists(Principal(issuer=ISSUER, subject="cleo", app="x"))) == ["Our wishes"]  # theirs to share
