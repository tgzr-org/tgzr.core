"""Boost & Trust in the client's shell, against live orgs: one that is its own points org, then
one whose points are in a linked org (V3-D89)."""

from __future__ import annotations

import sys
from datetime import timedelta
from importlib.metadata import entry_points
from types import SimpleNamespace

import pytest
import tgzr.orgs.modules.boosts.server as boosts_server
import tgzr.orgs.modules.points.server as points_server
import tgzr.orgs.modules.points_client.server as client_server
from nc_helpers import FakeAgent, client_runtime, until, wait_until
from nc_live import *  # noqa: F403 - the live org fixtures
from nicegui import run, ui
from nicegui.testing import User
from org_conftest import ISSUER, make_org_settings
from tgzr.edge.agent.client import AgentError
from tgzr.edge.nice_apps.points import PointsPlugin
from tgzr.edge.nice_apps.points.app import State, app, state
from tgzr.edge.nice_apps.points.service import DefaultPoints, PointsService, Spending
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP
from tgzr.edge.nice_client.ui import build_ui, prepare
from tgzr.libs.nice.tools.juice import Juice
from tgzr.orgs.connect import OrgSession, StaticToken
from tgzr.orgs.modules.points_client import contract as client
from tgzr.orgs.org.auth import system_principal
from xorg_helpers import link, settle, start_org

points_app = sys.modules["tgzr.edge.nice_apps.points.app"]  # the package's `app` is the NiceApp
A = system_principal("test")
HERE = "https://here.test"

shop = NiceApp("shop", title="Shop", client_api=">=4,<5")  # an app that charges points
till = shop.require(PointsService)
sales: list = []
prepared: list = []
cancelled: list = []


@shop.page("/")
def shop_page() -> None:
    async def buy() -> None:
        def prepare(amount: int) -> str:
            prepared.append(amount)
            return f"sale-{len(prepared)}"

        sales.append(
            await till.get().pay(
                "trust", app="shop", what="Buy a hat", minimum=10, prepare=prepare, cancel=cancelled.append
            )
        )

    ui.button("Buy", on_click=buy).mark("shop-buy")
    ui.element().classes("w-64 h-32").mark("shop-tile")


@pytest.fixture
def first_party_modules():
    return [points_server.module, boosts_server.module, client_server.module]


@pytest.fixture
def org_settings(config, tmp_path):
    return make_org_settings(config, tmp_path, public_url=HERE)


@pytest.fixture(autouse=True)
def fresh_state():
    for name, value in vars(State()).items():
        setattr(state, name, value)
    sys.modules["tgzr.edge.nice_apps.points.people"]._known.clear()
    sales.clear(), prepared.clear(), cancelled.clear()


def stop(rt) -> None:
    if rt.live is not None:
        rt.live.stop()
    if rt.document_push is not None:
        rt.document_push.stop()
    if rt.document_sync is not None:
        rt.document_sync.cancel()


class Side:
    def __init__(self, org) -> None:
        self.org = org
        self.bob = org.member_book.by_identity(ISSUER, "bob").id

    def choose(self, url: str) -> None:
        self.run(
            "settings.Value", "set", {"entity_id": None, "key": "points_client.points_org", "values": {"url": url}}
        )

    def grant(self, kind: str, amount: int, sub: str = "alice") -> None:
        self.run("points.Wallet", "grant", {"kind": kind, "amount": amount, "to": f"{ISSUER}|{sub}"})

    def run(self, topic: str, name: str, payload: dict) -> None:
        self.org.commands.execute(A, topic, name, payload)
        wait_until(lambda: all(s["lag"] == 0 for s in self.org.followers.status().values()))


@pytest.fixture
def started(nc_live, org, issuer):
    url, _ids = nc_live
    org.authenticator.authenticate(issuer.token(sub="bob"))
    rt = client_runtime(url, issuer.token(sub="alice"), plugins=[app, shop], agent=FakeAgent())
    prepare(rt)
    build_ui(rt)
    assert rt.session is not None and rt.session.signed_in()
    yield rt, Side(org)
    stop(rt)


def test_the_entry_point_is_declared():
    [ep] = [e for e in entry_points(group=ENTRY_POINT_GROUP) if e.name == "points"]
    assert ep.load() is PointsPlugin and PointsPlugin().get_app() is app
    assert list(app.pages) == ["/", "/preferences"] and list(app.widgets) == ["balance", "ring"]
    [provision] = app.provisions
    assert (provision.contract, provision.implementation) == (PointsService, DefaultPoints)


async def test_without_a_points_org_the_page_says_what_to_do(user: User, started):
    await user.open("/apps/points")
    await user.should_see(marker="points-unavailable", retries=60)
    await user.should_see("An org admin can choose one", retries=20)


async def test_the_days_boosts_come_by_themselves_and_are_given(user: User, started, monkeypatch):
    _rt, side = started
    said = []
    monkeypatch.setattr(
        points_app, "host", SimpleNamespace(get=lambda: SimpleNamespace(notify=lambda *a: said.append(a)))
    )
    side.choose(HERE)
    await user.open("/apps/points")  # connecting claims
    await until(lambda: state.wallet is not None and state.wallet.balances["boost"].amount == 110, timeout=10)
    await until(lambda: said == [("+110 boosts", "Daily boosts")])
    await user.should_see("Daily boosts", retries=60)
    await user.should_see(marker="points-bonus-base", retries=60)
    await user.should_see(marker="points-bonus-times")
    shown = {m: [e.text for e in user.find(marker=f"points-bonus-{m}").elements] for m in ("base", "times")}
    assert shown == {"base": ["10"], "times": ["1"]}
    await user.should_see("streak bonus")
    [help_] = user.find(marker="points-bonus-help").elements
    assert "up to 20 times" in help_.text
    await user.should_see("0 of the 5 boosts of your next trust")
    assert await run.io_bound(points_app.claim_all) == []  # once a day

    user.find(marker="points-give-boost").click()
    await user.should_see(marker="points-give-dialog", retries=60)
    [dialog_send] = user.find(marker="points-give-send").elements
    assert not dialog_send.enabled
    from tgzr.edge.nice_apps.points.dialogs import give

    await run.io_bound(give, "boost", 25, side.bob)
    await run.io_bound(points_app.refresh)
    assert state.wallet.balances["boost"].amount == 85
    await user.should_see("Boosted", retries=60)
    await user.should_see("bob", retries=60)
    await user.should_see(marker="points-give-dialog")  # still open: the page was redrawn under it
    user.find("Cancel").click()
    await user.should_not_see(marker="points-give-dialog", retries=20)
    scores = await run.io_bound(DefaultPoints(app).scores, [side.bob])
    assert scores[side.bob]["trust"].amount == 5


async def test_boosting_someone_from_the_dialog(user: User, started, monkeypatch):
    _rt, side = started
    side.choose(HERE)
    side.grant("boost", 300)
    played = []
    monkeypatch.setattr(Juice, "run_method", lambda self, name, *a, **k: played.append(name))

    @shop.page("/friend")
    def friend() -> None:
        ui.button("Boost bob", on_click=lambda: till.get().give(side.bob)).mark("shop-give")

    try:
        await user.open("/apps/shop/friend")
        await user.should_see(marker="shop-give", retries=60)
        await until(lambda: state.wallet is not None and state.wallet.balances["boost"].amount == 410, timeout=10)
        user.find(marker="shop-give").click()
        await user.should_see(marker="points-give-amount", retries=60)
        [send] = user.find(marker="points-give-send").elements
        assert send.enabled  # bob is chosen already
        [amount] = user.find(marker="points-give-amount").elements
        amount.set_value(120)
        await user.should_see("about 24 for them", retries=20)
        [shown] = user.find(marker="points-amount-now").elements
        assert (shown.text, shown.style["--share"]) == ("120", "0.29")  # 120 of 410: it grows with it
        user.find(marker="points-give-send").click()
        await user.should_see("Boosted!", retries=60)  # the button says it, and stays to be seen
        await user.should_see(marker="points-give-dialog")
        assert {"bounce", "squash", "hop", "burst", "fireworks"} <= set(played)
        await user.should_see("Boosted bob with 120", retries=60)
        await user.should_not_see(marker="points-give-dialog", retries=20)
        await until(lambda: DefaultPoints(app).scores([side.bob])[side.bob]["trust"].amount == 24, timeout=10)
    finally:
        del shop.pages["/friend"]


async def test_the_history_goes_by_week_and_says_what_was_paid(user: User, started, monkeypatch):
    rt, side = started
    side.choose(HERE)
    side.grant("trust", 40)
    body = {"kind": "trust", "amount": 15, "org": HERE, "app": "shop", "reference": "hat-1"}
    await run.io_bound(rt.session.command, "points.Wallet.spend", body)
    await run.io_bound(rt.session.command, "points.Wallet.spend", {**body, "app": "other", "reference": "x"})
    DefaultPoints(app).explain("shop", lambda refs: {r: Spending("A red hat", "/apps/shop") for r in refs})
    await user.open("/apps/points")
    await user.should_see("A red hat", retries=60)
    await user.should_see(marker="points-move-link")
    await user.should_see("Trusted in other")
    await user.should_see(marker="points-week")
    [older] = user.find(marker="points-older").elements
    assert not older.enabled  # nothing before

    # A week later, seen from then.
    views = sys.modules["tgzr.edge.nice_apps.points.views"]
    real = views.monday
    monkeypatch.setattr(views, "monday", lambda t: real(t if t.tzinfo else t + timedelta(days=7)))
    await user.open("/apps/points")
    await user.should_see("Nothing this week.", retries=60)
    user.find(marker="points-older").click()
    await user.should_see("A red hat", retries=60)
    user.find(marker="points-newer").click()
    await user.should_see("Nothing this week.", retries=60)


async def test_the_widget_celebrates_what_goes_up(user: User, started, monkeypatch):
    _rt, side = started
    side.choose(HERE)
    played = []
    monkeypatch.setattr(Juice, "run_method", lambda self, name, *a, **k: played.append(name))

    @shop.page("/home")
    def home() -> None:
        shop.render_widget("widget:points:balance")

    try:
        await user.open("/apps/shop/home")
        await until(lambda: state.wallet is not None and state.wallet.balances["boost"].amount == 110, timeout=10)
        await user.should_see(marker="points-gauge-boost", retries=60)
        gauge = {k: next(iter(user.find(marker=f"points-gauge-{k}").elements)) for k in ("streak", "boost", "trust")}
        await until(lambda: [g.text for g in gauge.values()] == ["1", "110", "0"], timeout=10)
        await until(lambda: state.greet == "" and "burst" in played, timeout=10)  # the sign-in's own
        played.clear()
        side.grant("trust", 7)
        await run.io_bound(points_app.refresh)
        await until(lambda: played == ["hop", "burst"] * 2, timeout=10)  # the widget, and the ring in the header
        assert gauge["trust"].text == "7"
        await run.io_bound(points_app.refresh)  # nothing new: nothing is drawn, nothing played
        user.find(marker="points-widget").click()
        await user.should_see(marker="points-details", retries=60)
        await user.should_see(marker="points-details-open")
    finally:
        del shop.pages["/home"]


async def test_the_ring_is_in_the_header_unless_one_says_no(user: User, started, monkeypatch):
    _rt, side = started
    side.choose(HERE)
    side.grant("trust", 7)
    played = []
    monkeypatch.setattr(Juice, "run_method", lambda self, name, *a, **k: played.append((name, *a[1:])))
    await user.open("/apps/shop")
    await until(lambda: state.wallet is not None and state.wallet.balances["boost"].amount == 110, timeout=10)
    await user.should_see(marker="points-ring", retries=60)
    one = lambda marker: next(iter(user.find(marker=marker).elements))  # noqa: E731
    await until(lambda: one("points-ring-streak").text == "1", timeout=10)
    assert one("points-arc-boost").props["stroke-dasharray"] == "94.0 360"  # all are left to give
    assert one("points-arc-streak").props["stroke-dasharray"] == "4.7 360"  # 1 of 20
    greeting = [("hop", 1.0), ("burst", "stars", 1.5, ["#ff4cff", "#ffff4c", "#4cffff"])]
    await until(lambda: played == greeting, timeout=10)  # signing in, once
    played.clear()
    side.grant("trust", 1)
    await run.io_bound(points_app.refresh)
    await until(lambda: played == [("hop", 1.0), ("burst", "stars", 1.5, ["#4cffff"])], timeout=10)
    user.find(marker="points-ring").click()
    await user.should_see(marker="points-details", retries=60)

    await user.open("/apps/points/preferences")
    await user.should_see(marker="points-in-header", retries=60)
    [switch] = user.find(marker="points-in-header").elements
    switch.set_value(False)
    assert points_app.current_preferences().in_header is False
    await user.should_not_see(marker="points-ring", retries=20)


async def test_signing_in_again_reads_and_celebrates_at_once(user: User, started, monkeypatch):
    rt, side = started
    side.choose(HERE)
    played = []
    monkeypatch.setattr(Juice, "run_method", lambda self, name, *a, **k: played.append(name))
    monkeypatch.setattr(points_app, "ARRIVE", (0, 0.1, 0.1, 0.1))
    real, failing = points_app.points_org, []

    def points_org():
        if failing:
            raise ConnectionError(failing.pop())
        return real()

    monkeypatch.setattr(points_app, "points_org", points_org)
    await user.open("/apps/shop")
    await until(lambda: played == ["hop", "burst"], timeout=10)
    await user.open("/apps/shop")  # another page of the same sign-in
    await until(lambda: state.wallet is not None)
    assert await points_app.arrive() is False and state.greet == ""

    played.clear()
    rt.session._set_signed_in(False), rt.session._set_signed_in(True)
    failing += ["not yet", "nor now"]  # the points org takes a moment
    assert await points_app.arrive() is True
    assert state.wallet is None  # not what the one before had
    await until(lambda: played == ["hop", "burst"], timeout=10)
    assert state.wallet is not None and failing == []


async def test_paying_asks_first_and_gives_a_receipt(user: User, started):
    _rt, side = started
    side.choose(HERE)
    side.grant("trust", 45)
    await user.open("/apps/shop")
    await user.should_see(marker="shop-buy", retries=60)
    user.find(marker="shop-buy").click()
    await user.should_see(marker="points-pay-dialog", retries=60)
    await user.should_see("You have 45")
    assert prepared == []  # nothing happens before the person agrees
    user.find("Cancel").click()
    await until(lambda: sales == [None])

    user.find(marker="shop-buy").click()
    await user.should_see(marker="points-pay-amount", retries=60)
    [amount] = user.find(marker="points-pay-amount").elements
    amount.set_value(46)
    [send] = user.find(marker="points-pay-send").elements
    assert not send.enabled
    amount.set_value(20)
    assert send.enabled
    user.find(marker="points-pay-send").click()
    await until(lambda: len(sales) == 2, timeout=10)
    assert (sales[1].reference, sales[1].amount) == ("sale-1", 20) and sales[1].receipt
    assert state.wallet.balances["trust"].amount == 25
    assert await run.io_bound(till.get().receipt, "sale-1")
    assert await run.io_bound(till.get().receipt, "sale-9") is None


async def test_a_refused_payment_is_undone_and_an_unsure_one_is_not_paid_twice(user: User, started, monkeypatch):
    rt, side = started
    side.choose(HERE)
    side.grant("trust", 30)
    await user.open("/apps/shop")
    await user.should_see(marker="shop-buy", retries=60)
    user.find(marker="shop-buy").click()
    await user.should_see(marker="points-pay-amount", retries=60)
    # Spent on another machine since the dialog opened.
    s = rt.session
    body = {"kind": "trust", "amount": 25, "org": HERE, "app": "x", "reference": "elsewhere"}
    await run.io_bound(s.command, "points.Wallet.spend", body)
    user.find(marker="points-pay-send").click()
    await user.should_see("not enough trust", retries=60)
    assert cancelled == ["sale-1"] and sales == []

    side.grant("trust", 20)
    real, failed = s.command, []

    def cut(ref, payload=None, **kw):
        done = real(ref, payload, **kw)
        if not failed and "spend" in str(getattr(ref, "name", ref)):
            failed.append(1)
            raise ConnectionError("the line dropped")  # paid, and the answer never came
        return done

    monkeypatch.setattr(s, "command", cut)
    user.find(marker="points-pay-send").click()
    await user.should_see("you will not pay twice", retries=60)
    assert cancelled == ["sale-1"]
    user.find(marker="points-pay-send").click()
    await until(lambda: len(sales) == 1, timeout=10)
    assert sales[0].reference == "sale-2" and prepared == [10, 10]
    assert state.wallet.balances["trust"].amount == 5 + 20 - 10


async def test_too_little_to_pay_says_how_to_get_more(user: User, started):
    _rt, side = started
    side.choose(HERE)
    await user.open("/apps/shop")
    await user.should_see(marker="shop-buy", retries=60)
    user.find(marker="shop-buy").click()
    await user.should_see(marker="points-pay-short", retries=60)
    await user.should_see("You get trust when people boost you.")
    user.find("Close").click()
    await until(lambda: sales == [None])


async def test_points_in_a_linked_org(tmp_path, issuer, monkeypatch):
    studio = bank = rt = None
    try:
        bank = start_org(tmp_path, issuer, "bank", [points_server.module, boosts_server.module])
        studio = start_org(tmp_path, issuer, "studio", [client_server.module])
        bank.org.seed_access(), studio.org.seed_access()
        assert bank.command("org.Membership.set_policy", {"open": True, "groups": []}).status_code == 200
        link(studio, bank, connections=["points_client"], accept={"connections": [{"for_app": "points_client"}]})
        settle(studio, bank)
        key = {"entity_id": None, "key": "points_client.points_org", "values": {"url": bank.url}}
        assert studio.command("settings.Value.set", key, sub=studio.admin).status_code == 200
        settle(studio)
        asked = []

        def connection(url, *, app):
            asked.append((url, app))
            return OrgSession(url, StaticToken(bank.token(studio.admin)))

        rt = client_runtime(studio.url, studio.token(studio.admin), plugins=[app], agent=FakeAgent())
        monkeypatch.setattr(rt.agent, "connection", connection)
        [(rule, kind)] = await run.io_bound(points_app.claim_all)
        assert (rule.available, kind.name) == (110, "boost")
        assert set(asked) == {(bank.url, client.CONNECTION)} and len(asked) == 1  # one session, kept
        assert state.wallet.owner == f"{ISSUER}|{studio.admin}"
    finally:
        for live in (studio, bank):
            if live is not None:
                live.stop()


async def test_connecting_to_the_points_org(user: User, started, monkeypatch):
    """Not signed in to the points org: a button instead of an error, on the page and in the card."""
    rt, side = started
    side.choose(HERE)
    bank = "https://bank.test"
    signed_in, asked, refused = [False], [], [True]

    def points_org():
        status = client.Status(state="ready", url=bank, name="Bank")
        state.status = status
        if not signed_in[0]:
            raise AgentError("not signed in to https://bank.test: run ...", 401, {"code": "not_signed_in"})
        return rt.session, status

    def connect(url: str) -> None:
        asked.append(url)
        if refused[0]:
            raise AgentError("timed out", 400, {})
        signed_in[0] = True

    monkeypatch.setattr(points_app, "points_org", points_org)
    monkeypatch.setattr(rt.agent, "connect", connect)
    await user.open("/apps/points")
    await user.should_see(marker="points-connect", retries=60)
    await user.should_see("You are not connected to Bank yet", retries=20)
    await user.should_not_see("tgzr signin")
    user.find(marker="points-connect").click()
    await user.should_see("The sign-in to Bank did not work: timed out", retries=40)
    refused[0] = False
    user.find(marker="points-connect").click()
    await user.should_see(marker="points-kind-boost", retries=60)  # the wallet, and the day's boosts
    await until(lambda: state.wallet is not None and state.wallet.balances["boost"].amount == 110, timeout=10)
    await user.should_not_see(marker="points-connect")
    assert asked == [bank, bank] and not state.connect and not state.connecting


async def test_another_person_never_sees_the_points_of_the_one_before(user: User, started, monkeypatch):
    rt, side = started
    side.choose(HERE)
    await user.open("/apps/points")
    await user.should_see(marker="points-kind-boost", retries=60)
    await until(lambda: state.wallet is not None, timeout=10)
    # They sign out: gone at once, before anything is read again.
    rt.session.sign_out()
    assert state.wallet is None and state._wallet is not None

    # Another person signs in here; the sign-in to the points org is not theirs.
    def points_org():
        state.status = client.Status(state="ready", url="https://bank.test", name="Bank")
        raise AgentError("the sign-in is not the one of", 401, {"code": "signed_in_as_another"})

    monkeypatch.setattr(points_app, "points_org", points_org)
    rt.session.me_cached()
    assert state.wallet is None
    await user.open("/apps/points")
    await user.should_see("Someone else is signed in to Bank here", retries=60)
    await user.should_see(marker="points-connect", retries=20)
    await user.should_not_see(marker="points-kind-boost")
    assert state.wallet is None and state._wallet is None


def test_the_ring_is_placed_as_the_tgzr_logo():
    """Clockwise from the top: cyan, yellow, magenta."""
    from tgzr.edge.nice_apps.points.colors import LIGHTS

    views = sys.modules["tgzr.edge.nice_apps.points.views"]
    assert [LIGHTS[name] for name in views.AROUND] == ["#00ffff", "#ffff00", "#ff00ff"]


def test_a_message_offers_to_boost_its_author_but_never_oneself():
    boost = app.actions["boost"]
    assert set(boost.contexts) == {"talky.message", "talky.message_hover"} and boost.modules == ("points_client",)
    offered = lambda **item: bool(boost.when(SimpleNamespace(item=SimpleNamespace(**item))))  # noqa: E731
    assert offered(author="b0b", mine=False)
    assert not offered(author="me", mine=True) and not offered(author="", mine=False)
