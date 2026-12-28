"""The Boost & Trust page and its widget."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from nicegui import run, ui
from tgzr.edge.nice_apps.points import people
from tgzr.edge.nice_apps.points.app import (
    HEADER_READ_EVERY,
    READ_EVERY,
    app,
    arrive,
    claim,
    connect,
    current_preferences,
    in_words,
    points_org,
    refresh,
    set_preferences,
    state,
)
from tgzr.edge.nice_apps.points.colors import BOOST, STREAK, TRUST, color, fill, ink, lights
from tgzr.edge.nice_apps.points.dialogs import give_dialog
from tgzr.edge.nice_apps.points.look import (
    Rises,
    balance,
    bonus,
    ensure_css,
    follow,
    giver_of,
    next_one,
    number,
    when,
)
from tgzr.edge.nice_apps.points.service import Spending, explain_spending
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.libs.nice.tools.juice import juice
from tgzr.orgs.modules.points import contract as points

log = logging.getLogger("tgzr.edge.nice_apps.points")

NEEDS = ["points_client"]
FLAME = "local_fire_department"


def streak() -> int:
    """The days in a row of the rule that counts some."""
    rules = state.wallet.rules if state.wallet else []
    return next((int(r.state["streak"]) for r in rules if r.state.get("streak")), 0)


# -- the page ------------------------------------------------------------------------------------------


@app.page("/", title="Boost & Trust")
async def index() -> None:
    if not await app.modules_available(NEEDS):
        return
    with ui.column().classes("w-full max-w-3xl mx-auto gap-4 p-4"):
        body = ui.column().classes("w-full gap-4")
        rises = Rises()

        def draw() -> None:
            body.clear()
            with body:
                cards = _wallet()
                risen = [k for k in rises.risen() if k in cards]
                if risen:  # once the new cards are there
                    ui.timer(0.3, lambda: [_cheer(cards[k], k) for k in risen], once=True)

        draw()
        follow(draw)
        history = History()
        history.build()
    await run.io_bound(refresh)
    await history.reload()


def _cheer(element: ui.element, *kinds: str) -> None:
    juice().hop(element)
    juice().burst(element, "stars", 1.5, lights(*kinds))


def _connect() -> None:
    """The way to the points org, when the user is not signed in to it."""
    if state.connecting:
        ui.label("Your browser is open: finish there.").classes("text-sm opacity-70").mark("points-connecting")
    button = ui.button("Open the browser again" if state.connecting else "Connect", icon="login", on_click=connect)
    button.mark("points-connect").props("flat" if state.connecting else "")


def _wallet() -> dict[str, ui.element]:
    """The cards; those of the kinds, by name."""
    if state.wallet is None:
        if state.error:
            with ui.card().classes("w-full items-center gap-2 p-6").mark("points-unavailable"):
                ui.icon("link_off", size="lg").classes("opacity-60")
                ui.label(state.error).classes("text-center")
                if state.connect:
                    _connect()
                else:
                    ui.button("Try again", on_click=lambda: run.io_bound(refresh)).props("flat")
        else:
            ui.spinner().classes("self-center")
        return {}
    cards = {}
    with ui.row().classes("w-full gap-4 items-stretch"):
        for kind in state.kinds.values():
            with ui.card().classes("grow basis-64 gap-1").mark(f"points-kind-{kind.name}") as cards[kind.name]:
                _kind(kind)
    for rule in state.wallet.rules:
        with ui.card().classes("w-full gap-1").mark(f"points-rule-{rule.name}"):
            with ui.row().classes("w-full items-center gap-2 no-wrap"):
                ui.icon(FLAME, size="sm", color=ink(STREAK))
                ui.label(rule.title).classes("text-lg")
                ui.space()
                if rule.available > 0:
                    ui.button(f"Get {number(rule.available)}", on_click=claim).mark(f"points-claim-{rule.name}")
            if rule.base:
                bonus(rule)
            else:
                ui.label(rule.description).classes("text-sm opacity-70")
    return cards


def _kind(kind: points.KindInfo) -> None:
    held = balance(kind.name)
    with ui.row().classes("items-center gap-2 no-wrap"):
        ui.icon(kind.icon or "toll", size="md", color=ink(kind.name))
        ui.label(number(held.amount)).classes("text-h4").mark(f"points-amount-{kind.name}")
        ui.label(kind.title).classes("text-lg opacity-80")
    ui.label(kind.description).classes("text-sm opacity-70")
    if kind.gives and (got := state.kinds.get(kind.gives)):
        ui.label(f"{kind.per} {kind.title.lower()} give 1 {got.title.lower()}").classes("text-sm opacity-70")
        ui.space()
        button = ui.button(f"{kind.verb} someone", icon=kind.icon or None, on_click=lambda: give_dialog(kind=kind.name))
        button.classes("self-center my-1").mark(f"points-give-{kind.name}").set_enabled(held.amount > 0)
        fill(button, kind.name)
    elif held.earned:
        ui.label(f"{number(held.earned)} received in total").classes("text-sm opacity-70")
    if giver_of(kind.name):
        ui.space()
        next_one(kind)


# -- the history -----------------------------------------------------------------------------------------


def monday(t: datetime) -> datetime:
    """The start of ``t``'s week, in the user's time."""
    local = t.astimezone()
    day = (local - timedelta(days=local.weekday())).date()
    return datetime(day.year, day.month, day.day).astimezone()


class History:
    """What came in and went out, a week at a time, newest first; follows the wallet."""

    def __init__(self) -> None:
        self.weeks: list[datetime] = []  # the weeks left on the way to the one shown
        self.week = monday(datetime.now())
        self.moves: list[points.Move] = []
        self.spent: dict[tuple[str, str], Spending] = {}
        self.next: int | None = None
        self.older: datetime | None = None

    def build(self) -> None:
        self.box = ui.column().classes("w-full gap-0").mark("points-history")
        follow(self.reload)

    async def reload(self) -> None:
        self.moves, self.next = [], None
        if not self.weeks:
            self.week = monday(datetime.now())  # a new one may have started
        if state.wallet is None:
            self.box.clear()
            return
        await self.more()

    async def go_older(self) -> None:
        if self.older is not None:
            self.weeks.append(self.week)
            self.week = monday(self.older)
            await self.reload()

    async def go_newer(self) -> None:
        if self.weeks:
            self.week = self.weeks.pop()
            await self.reload()

    def _read(self) -> points.HistoryPage:
        org, status = points_org()
        until = monday(self.week + timedelta(days=8))  # eight: a week may have a day of 25 hours
        page = org.query(points.history, {"limit": 100, "before": self.next, "since": self.week, "until": until})
        people.look_up(m.other for m in page.moves)
        self.spent.update(explain_spending(status.org_url, page.moves))
        return page

    async def more(self) -> None:
        try:
            page = await run.io_bound(self._read)
        except Exception as e:  # noqa: BLE001 - said where the history would be
            self.box.clear()
            with self.box:
                ui.label(in_words(e)).classes("text-negative")
            return
        if page is None or self.box.is_deleted:  # the page was left meanwhile
            return
        self.moves = [*self.moves, *page.moves] if self.next is not None else page.moves
        self.next, self.older = page.next, page.older
        self.draw()

    def title(self) -> str:
        if not self.weeks:
            return "This week"
        last = self.week + timedelta(days=6)
        return f"{self.week:%b %d} – {last:%b %d}" + (f", {last:%Y}" if last.year != datetime.now().year else "")

    def draw(self) -> None:
        self.box.clear()
        with self.box:
            with ui.row().classes("w-full items-center gap-1 no-wrap"):
                ui.label("History").classes("text-lg")
                ui.space()
                older = ui.button(icon="chevron_left", on_click=self.go_older).props("flat round dense")
                older.tooltip("Older").mark("points-older").set_enabled(self.older is not None)
                ui.label(self.title()).classes("text-sm min-w-28 text-center").mark("points-week")
                newer = ui.button(icon="chevron_right", on_click=self.go_newer).props("flat round dense")
                newer.tooltip("Newer").mark("points-newer").set_enabled(bool(self.weeks))
            if not self.moves:
                ui.label("Nothing this week.").classes("opacity-60 py-2")
            with ui.list().classes("w-full"):
                for move in self.moves:
                    _move(move, self.spent.get((move.app, move.reference)))
            if self.next is not None:
                ui.button("More", on_click=self.more).props("flat").mark("points-more")


def _move(move: points.Move, spending: Spending | None) -> None:
    kind = state.kinds.get(move.kind)
    past = kind.past if kind else "Used"
    with ui.item().classes("px-1").mark("points-move"):
        with ui.item_section().props("avatar"):
            ui.icon((kind.icon if kind else "") or "toll", color=ink(move.kind)).classes(
                "" if move.amount > 0 else "opacity-50"
            )
        with ui.item_section():
            with ui.row().classes("items-center gap-2 min-w-0"):
                if move.what in ("gave", "received"):
                    who = people.name_of(move.other, move.other_name)
                    giver = giver_of(move.kind) if move.what == "received" else kind
                    if move.what == "gave":
                        ui.label(past)
                    people.face(move.other, who)
                    ui.label(who).classes("font-medium")
                    if move.what == "received":
                        with_ = f" with {number(move.given)}" if move.given else ""
                        ui.label(f"{(giver.past if giver else 'gave').lower()} you{with_}")
                elif move.what == "spent" and spending is not None:
                    ui.label(past)
                    if spending.url:
                        ui.link(spending.title, spending.url).classes("font-medium").mark("points-move-link")
                    else:
                        ui.label(spending.title).classes("font-medium")
                else:
                    rules = {r.name: r.title for r in state.wallet.rules} if state.wallet else {}
                    text = {
                        "earned": rules.get(move.rule, move.rule),
                        "granted": move.reason or "Granted",
                        "spent": f"{past} in {move.app}",
                    }
                    ui.label(text.get(move.what, move.what))
            ui.item_label(when(move.at)).props("caption")
        with ui.item_section().props("side"):
            sign = "+" if move.amount > 0 else "−" if move.amount else ""
            ui.label(f"{sign}{number(abs(move.amount))}")


# -- the preferences ---------------------------------------------------------------------------------------


@app.page("/preferences", title="Preferences")
def preferences_page() -> None:
    with ui.column().classes("w-full max-w-3xl mx-auto gap-2 p-4"):
        ui.label("Preferences").classes("text-2xl")
        ui.label("Kept for you in this org: saved on this machine, then synced to your other ones.").classes(
            "opacity-70"
        )
        now = current_preferences()
        ui.switch(
            "Show my boosts and trust in the header",
            value=now.in_header,
            on_change=lambda e: set_preferences(in_header=bool(e.value)),
        ).mark("points-in-header")
        ui.switch(
            "Tell me when I earn points",
            value=now.notify,
            on_change=lambda e: set_preferences(notify=bool(e.value)),
        ).mark("points-notify")


# -- the widgets -------------------------------------------------------------------------------------------


def _levels() -> dict[str, tuple[int, float, str]]:
    """What the gauges show, streak first: how many, how full, and in words. Empty: no wallet."""
    if state.wallet is None:
        return {}
    days = streak()
    found = {STREAK: (days, _bonus_level(), f"{days} {'day' if days == 1 else 'days'} in a row")}
    for kind in state.kinds.values():
        held = balance(kind.name)
        found[kind.name] = (held.amount, *_level(kind, held))
    return found


def _bonus_level() -> float:
    """How far the streak's bonus is on the way to its best."""
    rule = next((r for r in state.wallet.rules if r.most_times), None) if state.wallet else None
    return rule.times / rule.most_times if rule is not None else 0.0


def _level(kind: points.KindInfo, held: points.Balance) -> tuple[float, str]:
    """A gauge's level and what it says: on the way to the next one for what others give, else
    what is left to give of all that was earned."""
    amount, giver = f"{number(held.amount)} {kind.title.lower()}", giver_of(kind.name)
    if giver is not None:
        rest = balance(giver.name).rest
        return rest / giver.per, f"{amount}, and {rest} of the {giver.per} {giver.title.lower()} of the next one"
    left = held.amount / held.earned if held.earned else 0.0
    return left, f"{amount}: {left:.0%} of all you earned is left to give"


def _nothing() -> None:
    ui.icon("rocket_launch", size="sm").classes("opacity-50 m-auto").tooltip(state.error or "Boost & Trust")


@app.widget(
    "balance",
    title="Boost & Trust",
    icon="rocket_launch",
    description="Your streak, your boosts and your trust. It celebrates when they go up.",
    size=(2, 1),
)
def balance_widget() -> None:
    ensure_css()
    root = ui.row().classes("w-full h-full items-center justify-evenly no-wrap cursor-pointer overflow-hidden gap-0")
    root.style("container-type: size;").mark("points-widget").on("click", details)
    rises, drawn = Rises(), {"names": None}
    gauges: dict[str, _Gauge] = {}

    def draw() -> None:
        levels = _levels()
        if drawn["names"] != list(levels):  # else the gauges only move
            drawn["names"] = list(levels)
            root.clear(), gauges.clear()
            with root:
                if not levels:
                    _nothing()
                for name in levels:
                    kind = state.kinds.get(name)
                    gauges[name] = _Gauge(name, FLAME if name == STREAK else (kind.icon if kind else "") or "toll")
        for name, level in levels.items():
            gauges[name].show(*level)
        for name in rises.risen():
            _cheer(gauges[name].ring, name)

    draw()
    follow(draw)


class _Gauge:
    """A ring around an icon and its number."""

    def __init__(self, name: str, icon: str) -> None:
        size = "min(76cqh, 29cqw)"
        self.ring = ui.circular_progress(0.0, min=0, max=1, show_value=False, size=size, color=ink(name))
        self.ring.props('show-value thickness="0.14"').classes("shrink-0 points-gauge")
        with self.ring, ui.column().classes("items-center justify-center gap-0"):
            ui.icon(icon, color=ink(name)).style("font-size: min(27cqh, 10cqw)")
            self.text = ui.label().style("font-size: min(20cqh, 7.5cqw); line-height: 1.1; font-weight: 700")
            self.text.classes("points-gauge-text").mark(f"points-gauge-{name}")
            self.tip = ui.tooltip("")

    def show(self, value: int, level: float, tip: str) -> None:
        self.text.set_text(number(value))
        self.ring.set_value(round(level, 3))
        self.tip.set_text(tip)


@app.widget(
    "ring",
    title="Boost & Trust, in one",
    icon="data_usage",
    description="Your streak, in a ring that shows how your streak, your boosts and your trust are doing.",
    size=(1, 1),
)
def ring_widget() -> None:
    root = ui.element("div").classes("w-full h-full flex items-center justify-center overflow-hidden")
    root.style("container-type: size;")
    with root:
        _ring("min(86cqh, 86cqw)", READ_EVERY)


@app.header
async def in_header(shown: NiceApp, path: str) -> None:
    """The ring, while there is a wallet to show and the user wants it. It celebrates a sign-in."""
    await arrive()
    box = ui.element("div").mark("points-header")

    def follow_preference() -> None:
        box.set_visibility(current_preferences().in_header and state.wallet is not None)

    with box:
        # The header has a color of its own in light mode too: the lights, not their dark shades.
        _ring("36px", HEADER_READ_EVERY, paint=color, header=True)
        follow_preference()
        follow(follow_preference, HEADER_READ_EVERY)


ARC, GAP = 94, 26  # degrees: three arcs, with room for their round ends
AROUND = (TRUST, BOOST, STREAK)  # clockwise from the top, as the lights of the TGZR logo


def _ring(size: str, every: float, *, paint: Callable[[str], str] = ink, header: bool = False) -> None:
    """One gauge for all: the streak in the middle, and an arc each, placed as in the TGZR
    logo: the trust on top, the boosts at the bottom right, the streak at the bottom left. The one in the ``header`` also celebrates a sign-in."""
    ensure_css()
    names, rises = (STREAK, BOOST, TRUST), Rises()
    levels: dict[str, ui.element] = {}
    ring = ui.element("div").classes("points-ring relative cursor-pointer shrink-0")
    ring.style(f"width: {size}; height: {size}; container-type: size").mark("points-ring").on("click", details)
    with ring:
        with ui.element("svg").props('viewBox="0 0 100 100"').classes("w-full h-full block"):
            for i, name in enumerate(AROUND):
                turn = f"transform: rotate({-90 - ARC / 2 + i * (ARC + GAP):g}deg); stroke: {paint(name)}"
                for full in (True, False):
                    arc = ui.element("circle").props('cx="50" cy="50" r="42" pathLength="360"').style(turn)
                    if full:
                        arc.props(f'stroke-dasharray="{ARC} 360"').style("opacity: .22")
                    else:
                        levels[name] = arc.classes("points-level").mark(f"points-arc-{name}")
        text = ui.label().classes("absolute inset-0 flex items-center justify-center font-bold")
        text.style("font-size: 40cqh; line-height: 1").mark("points-ring-streak")
        with ui.tooltip().classes("text-sm"):
            tips = {name: ui.label() for name in names}

    def draw() -> None:
        found = _levels()
        text.set_text(number(found[STREAK][0]) if found else "–")
        for name in names:
            _amount, level, tip = found.get(name, (0, 0.0, ""))
            levels[name].props(f'stroke-dasharray="{ARC * min(1.0, level):.1f} 360"')
            levels[name].style(f"opacity: {1 if level > 0 else 0}")  # a round end would show as a dot
            tips[name].set_text(tip)
        if not found:
            tips[STREAK].set_text(state.error or "Boost & Trust")
        risen = rises.risen()
        if header and not current_preferences().in_header:
            return  # hidden: nothing to celebrate from
        if header and (state.greet == "now" or (state.greet and risen)):
            ui.timer(0.6, greet, once=True)  # once the ring shows; what came in is part of it
        elif risen:
            _cheer(ring, *risen)

    def greet() -> None:
        if state.greet:
            state.greet = ""
            _cheer(ring, *names)

    draw()
    follow(draw, every)


def details() -> None:
    """The widget's card: everything at a glance, and the way to the app."""
    ensure_css()
    with ui.context.client.content, ui.dialog() as dialog:
        dialog.on("hide", dialog.delete)
        with ui.card().classes("w-[26rem] max-w-full gap-3").mark("points-details"):
            with ui.row().classes("w-full items-center no-wrap"):
                ui.label("Boost & Trust").classes("text-h6")
                ui.space()
                ui.button(icon="open_in_new", on_click=lambda: ui.navigate.to(app.url("/"))).props(
                    "flat round dense"
                ).tooltip("Open Boost & Trust").mark("points-details-open")
            if state.wallet is None:
                ui.label(state.error or "Your points are not read yet.")
                if state.connect:
                    ui.button("Connect", icon="login", on_click=lambda: (dialog.close(), connect())[1]).mark(
                        "points-connect"
                    )
            else:
                for rule in state.wallet.rules:
                    with ui.row().classes("items-center gap-2"):
                        ui.icon(FLAME, size="sm", color=ink(STREAK))
                        ui.label(rule.title)
                    if rule.base:
                        bonus(rule)
                for kind in state.kinds.values():
                    _kind(kind)
                    ui.separator()
    dialog.open()
