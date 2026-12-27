"""The wishlist, a wish's page, and the widget."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime
from inspect import isawaitable
from typing import Any

from nicegui import run, ui
from pydantic import BaseModel, Field
from tgzr.edge.nice_apps.points.colors import TRUST, ensure_colors, fill, ink
from tgzr.edge.nice_apps.points.look import gone
from tgzr.edge.nice_apps.wishes import dialogs
from tgzr.edge.nice_apps.wishes.app import (
    NEEDS,
    app,
    c,
    let_members_discuss,
    points_status,
    q,
    state,
    upvote,
    wish_context,
)
from tgzr.edge.nice_apps.wishes.look import face, read_pictures, status_chip, status_select
from tgzr.edge.nice_client.actions import ActionBar
from tgzr.edge.nice_client.context import EntityRef
from tgzr.orgs.modules.wishes import contract

log = logging.getLogger("tgzr.edge.nice_apps.wishes")

SHOWN = {
    "open": "Open",
    **contract.STATUSES,
    "all": "All",
}
OPEN = [s for s in contract.STATUSES if s not in contract.OVER]


def wish_url(wish_id: str) -> str:
    return app.url(f"/w/{wish_id}")


def number(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def when(t: datetime) -> str:
    return f"{t.astimezone():%b %d, %Y}"


def follow(redraw: Callable[[], Any]) -> None:
    """Call ``redraw`` when a wish or a vote changed, while the page or the tile shows."""
    if gone():
        return
    seen = {"version": state.version}

    async def check() -> None:
        if seen["version"] != state.version:
            seen["version"] = state.version
            result = redraw()
            if isawaitable(result):
                await result

    ui.timer(0.5, check)


def left(box: ui.element, *read: Any) -> bool:
    """Whether the page was left while ``read`` was being read: NiceGUI then gives None."""
    return box.is_deleted or any(r is None for r in read)


def _message(icon: str, text: str, marker: str) -> None:
    with ui.card().classes("w-full max-w-xl mx-auto mt-8 items-center gap-2 p-6").mark(marker):
        ui.icon(icon, size="lg").classes("opacity-60")
        ui.label(text).classes("text-center")


async def _ready() -> tuple[contract.Board, str] | None:
    """The board, and why voting is paused ("": it is not); None when the page said why it stops."""
    if not await app.modules_available(NEEDS):
        return None
    try:
        status = await run.io_bound(points_status)
        board = await run.io_bound(q, contract.board)
    except Exception as e:  # noqa: BLE001 - said in the page
        _message("cloud_off", str(e), "wishes-error")
        return None
    if status is None or board is None:  # the page was left meanwhile
        return None
    if status.state in ("not_chosen", "unavailable"):
        _message(
            "link_off",
            "Wishes are upvoted with trust: this app needs to connect to a points org. " + status.message,
            "wishes-no-points-org",
        )
        return None
    return board, status.message


# -- the list -----------------------------------------------------------------------------------------


@app.page("/", title="Wishes")
async def index() -> None:
    box = ui.column().classes("w-full")

    async def draw() -> None:
        box.clear()
        with box:
            ready = await _ready()
            if ready is None:
                return
            board, paused = ready
            if board.open:
                await WishList(board, paused).build()
            else:
                _not_open(board, draw)

    await draw()


def _not_open(board: contract.Board, created: Callable[[], Any]) -> None:
    if not board.can_open:
        _message("auto_awesome", "This org has no wishlist yet. An org admin can create it here.", "wishes-not-open")
        return
    with ui.card().classes("w-full max-w-xl mx-auto mt-8 gap-2 p-6").mark("wishes-create"):
        ui.label("Create your org's wishlist").classes("text-h6")
        ui.label("Members propose wishes and discuss them; you and the moderators accept them, then trust ranks them.")
        name = ui.input("Its name", value="Wishes").classes("w-full").mark("wishes-create-name")
        error = ui.label().classes("text-negative text-sm")

        @dialogs.in_page
        async def create() -> None:
            button.disable()
            try:
                if not board.title:  # else: opened already, its entity is on its way
                    await run.io_bound(c, contract.open_wishlist, {"title": name.value or "Wishes"})
                for _ in range(50):
                    found = await run.io_bound(q, contract.board)
                    if found.open:
                        break
                    await asyncio.sleep(0.2)
                else:
                    raise TimeoutError("The org is slow to create it: come back in a moment.")
                await run.io_bound(let_members_discuss, found.entity_id)
            except Exception as e:  # noqa: BLE001 - said in the page
                error.set_text(str(e))
                button.enable()
                return
            await created()

        button = ui.button("Create", icon="auto_awesome", on_click=create).mark("wishes-create-send")


class WishList:
    def __init__(self, board: contract.Board, paused: str) -> None:
        self.board, self.paused = board, paused
        self.show, self.sort, self.search, self.mine = "open", "top", "", False

    async def build(self) -> None:
        with ui.column().classes("w-full max-w-4xl mx-auto gap-3 p-4"):
            with ui.row().classes("w-full items-center gap-2"):
                ui.label(self.board.title).classes("text-h5")
                ui.space()
                if self.board.moderator:
                    _moderation_button(self.board.proposed)
                ui.button("Make a wish", icon="add", on_click=self.propose).mark("wishes-new")
            if self.paused:
                ui.label(f"Upvotes are paused. {self.paused}").classes("text-warning").mark("wishes-paused")
            with ui.row().classes("w-full items-center gap-2"):
                find = ui.input(placeholder="Search").props("dense clearable debounce=300").classes("grow")
                find.mark("wishes-search").on_value_change(lambda e: self.set(search=e.value or ""))
                status_select(SHOWN, self.show, lambda e: self.set(show=e.value)).props("dense").mark("wishes-show")
                ui.toggle({"top": "Top", "new": "New"}, value=self.sort, on_change=lambda e: self.set(sort=e.value))
                ui.checkbox("Mine", on_change=lambda e: self.set(mine=e.value)).mark("wishes-mine")
            self.rows = ui.list().props("separator").classes("w-full").mark("wishes-list")
        await self.draw()
        follow(self.draw)

    async def set(self, **changes: Any) -> None:
        for k, v in changes.items():
            setattr(self, k, v)
        await self.draw()

    async def draw(self) -> None:
        statuses = OPEN if self.show == "open" else [] if self.show == "all" else [self.show]
        params = {"statuses": statuses, "search": self.search, "mine": self.mine, "sort": self.sort}
        try:
            found = await run.io_bound(q, contract.list_wishes, params)
        except Exception as e:  # noqa: BLE001 - said in the list
            self.rows.clear()
            with self.rows:
                ui.label(str(e)).classes("text-negative")
            return
        if left(self.rows, found):
            return
        self.rows.clear()
        with self.rows:
            if not found:
                ui.label("No wish here yet." if not self.search else "Nothing found.").classes("opacity-60 p-4")
            for wish in found:
                _row(wish)

    async def propose(self) -> None:
        wish = await dialogs.write(on_similar=lambda i: ui.navigate.to(wish_url(i)))
        if wish:
            ui.notify("Proposed. It can be upvoted once a moderator accepts it.", type="positive")
            ui.navigate.to(wish_url(wish))


def _moderation_button(proposed: int) -> None:
    with ui.button("Moderation", icon="flag", on_click=lambda: ui.navigate.to(app.url("/moderation"))) as button:
        button.props("flat").mark("wishes-moderation-open")
        if proposed:
            ui.badge(str(proposed), color="negative").props("floating").mark("wishes-moderation-count")
            button.tooltip(f"{proposed} to accept or decline")


def _people(wish: contract.WishRow) -> None:
    """``2 people``, and their names when hovered."""
    people = ui.label(f"{wish.people} {'person' if wish.people == 1 else 'people'}").mark(f"wishes-people-{wish.id}")
    people.classes("underline decoration-dotted")
    with people, ui.tooltip().classes("text-sm"):
        for name in wish.supporters:
            ui.label(name or "someone")
        if wish.people > len(wish.supporters):
            ui.label(f"and {wish.people - len(wish.supporters)} more")


def trust_label(wish: contract.WishRow) -> ui.label:
    """Its trust, in the color of trust when some of it is the user's."""
    ensure_colors()
    label = ui.label(number(wish.trust))
    if wish.my_trust:
        label.classes("font-bold").style(f"color: {ink(TRUST)}").tooltip(f"{number(wish.my_trust)} of it is yours")
    return label


def _row(wish: contract.WishRow) -> None:
    with (
        ui.item(on_click=lambda: ui.navigate.to(wish_url(wish.id)))
        .props("clickable")
        .classes("w-full")
        .mark(f"wishes-row-{wish.id}")
    ):
        with ui.item_section().props("avatar").classes("items-center min-w-16"):
            trust_label(wish).classes("text-lg")
            ui.label("trust").classes("text-xs opacity-60")
        with ui.item_section():
            ui.item_label(wish.title).classes("text-base")
            with ui.item_label().props("caption"), ui.row().classes("items-center gap-1"):
                ui.label(wish.author_name or "Someone")
                if wish.people:
                    ui.label("·")
                    _people(wish)
        with ui.item_section().props("side"):
            status_chip(wish.status)


def _no_vote(wish: contract.WishRow, paused: str) -> str:
    """Why the wish cannot be upvoted now; empty when it can."""
    if paused:
        return f"Upvotes are paused. {paused}"
    if wish.status == "proposed":
        return "It can be upvoted once a moderator accepts it"
    return "" if wish.can_vote else f"It is {contract.STATUSES[wish.status].lower()}: it can no longer be upvoted"


# -- a wish -------------------------------------------------------------------------------------------------


@app.page("/w/{wish_id}")
async def wish_page(wish_id: str) -> None:
    ready = await _ready()
    if ready is None:
        return
    box = ui.column().classes("w-full max-w-3xl mx-auto gap-3 p-4")
    votes = Votes(wish_id)

    async def draw() -> None:
        try:
            wish = await run.io_bound(q, contract.get_wish, {"id": wish_id})
            if left(box, wish):
                return
            await run.io_bound(votes.read)
            await run.io_bound(read_pictures, [wish.author])
        except Exception as e:  # noqa: BLE001 - said in the page
            box.clear()
            with box:
                _message("search_off", str(e), "wishes-error")
            return
        kept = await run.io_bound(q, contract.get_wish, {"id": wish.merged_into}) if wish.merged_into else None
        if left(box):
            return
        box.clear()
        with box:
            _wish(wish, kept, *ready)
            votes.build()

    await draw()
    follow(draw)


def _wish(wish: contract.WishRow, kept: contract.WishRow | None, board: contract.Board, paused: str) -> None:
    @dialogs.in_page
    async def vote() -> None:
        try:
            if await upvote(wish, board.min_vote):
                ui.notify("Thank you, your trust counts.", type="positive")
        except Exception as e:  # noqa: BLE001 - paid: it is confirmed at the next connection
            ui.notify(f"Your vote will be counted later: {e}", type="warning")

    ui.button("All wishes", icon="arrow_back", on_click=lambda: ui.navigate.to(app.url("/"))).props("flat dense")
    with ui.row().classes("w-full items-start gap-4 no-wrap"):
        with ui.column().classes("items-center gap-0 min-w-20"):
            trust_label(wish).classes("text-h4").mark("wishes-trust")
            ui.label("trust").classes("text-sm opacity-60")
        with ui.column().classes("grow gap-1"):
            with ui.row().classes("items-start gap-1 no-wrap"):
                ui.label(wish.title).classes("text-h5").mark("wishes-page-title")
                if wish.can_edit and kept is None:
                    ui.button(icon="edit", on_click=lambda: dialogs.write(wish)).props("flat round dense").mark(
                        "wishes-edit"
                    ).tooltip("Edit")
            with ui.row().classes("items-center gap-2"):
                status_chip(wish.status)
                face(wish.author, wish.author_name, size=24)
                ui.label(f"{wish.author_name or 'Someone'}, {when(wish.created_at)}").classes("text-sm opacity-70")
            if wish.reason:
                ui.label(wish.reason).classes("text-sm").mark("wishes-page-reason")
    if kept is not None:
        with ui.row().classes("items-center gap-1").mark("wishes-merged"):
            ui.label("The same wish as")
            ui.link(kept.title, wish_url(kept.id))
    if wish.body:
        ui.markdown(wish.body).classes("w-full")  # sanitized: NiceGUI's default
    if wish.people:
        mine = f", {number(wish.my_trust)} of it yours" if wish.my_trust else ""
        people = "1 person" if wish.people == 1 else f"{wish.people} people"
        ui.label(f"{number(wish.trust)} trust from {people}{mine}.").classes("text-sm opacity-70")
    with ui.row().classes("w-full items-center gap-2"):
        if kept is None:
            why = _no_vote(wish, paused)
            with ui.element("div") as holder:  # a disabled button shows no tooltip of its own
                up = fill(ui.button("Upvote", icon="verified", on_click=vote).mark("wishes-upvote"), TRUST)
                up.set_enabled(not why)
            if why:
                holder.tooltip(why)
        if wish.entity_id:
            ActionBar(wish_context, item=EntityRef(id=wish.entity_id, type=contract.WISH_TYPE, name=wish.title))


class Votes:
    """Who trusted the wish, the latest first."""

    PAGE = 10

    def __init__(self, wish_id: str) -> None:
        self.wish_id = wish_id
        self.votes: list[contract.VoteRow] = []
        self.more = False

    def read(self) -> None:
        """Blocking: as many as were shown, or the first ones."""
        self._add(0, max(self.PAGE, len(self.votes)))

    def _add(self, skip: int, limit: int) -> None:
        page = q(contract.votes, {"wish_id": self.wish_id, "skip": skip, "limit": min(limit, 200)})
        read_pictures([v.member for v in page.votes])
        self.votes, self.more = [*self.votes[:skip], *page.votes], page.more

    def build(self) -> None:
        self.box = ui.column().classes("w-full gap-0").mark("wishes-votes")
        self.draw()

    def draw(self) -> None:
        self.box.clear()
        if not self.votes:
            return
        with self.box:
            ui.label("Trusted by").classes("text-lg pt-4")
            with ui.list().classes("w-full"):
                for vote in self.votes:
                    with ui.item().classes("px-1").mark("wishes-vote"):
                        with ui.item_section().props("avatar"):
                            face(vote.member, vote.name)
                        with ui.item_section():
                            ui.item_label(vote.name or "Someone")
                            ui.item_label(when(vote.at)).props("caption")
                        with ui.item_section().props("side"):
                            ui.label(f"+{number(vote.amount)}")
            if self.more:
                ui.button("Older", on_click=self.older).props("flat").mark("wishes-votes-older")

    async def older(self) -> None:
        await run.io_bound(self._add, len(self.votes), self.PAGE)
        self.draw()


# -- moderation ---------------------------------------------------------------------------------------------


@app.page("/moderation")
async def moderation_page() -> None:
    """For the moderators: every wish of a status, and changing it from the table."""
    ready = await _ready()
    if ready is None:
        return
    board, _paused = ready
    if not board.moderator:
        _message("lock", "Only the moderators of the wishes and the org admins come here.", "wishes-not-moderator")
        return
    with ui.column().classes("w-full max-w-5xl mx-auto gap-3 p-4"):
        ui.button("All wishes", icon="arrow_back", on_click=lambda: ui.navigate.to(app.url("/"))).props("flat dense")
        with ui.row().classes("w-full items-center gap-4"):
            ui.label("Moderation").classes("text-h5")
            ui.space()
            show = status_select({**contract.STATUSES, "all": "All"}, "proposed", label="Show")
            show.classes("min-w-36").mark("wishes-moderation-show")
        box = ui.column().classes("w-full").mark("wishes-moderation")

    async def draw() -> None:
        statuses = [] if show.value == "all" else [show.value]
        try:
            found = await run.io_bound(q, contract.list_wishes, {"statuses": statuses, "limit": 500, "sort": "top"})
        except Exception as e:  # noqa: BLE001 - said in the page
            box.clear()
            with box:
                ui.label(str(e)).classes("text-negative")
            return
        if left(box, found):
            return
        box.clear()
        with box:
            if not found:
                text = "Nothing waits for you." if show.value == "proposed" else "No wish here."
                ui.label(text).classes("opacity-60 p-4").mark("wishes-moderation-empty")
                return
            _moderation_table(found, draw)

    show.on_value_change(draw)
    await draw()
    follow(draw)


def _moderation_table(found: list[contract.WishRow], redraw: Callable[[], Any]) -> None:
    @dialogs.in_page
    async def change(wish: contract.WishRow, to: str) -> None:
        if to == "declined":  # not without a reason
            if await dialogs.change_status(wish, to) is None:
                await redraw()  # the status it still has
            return
        try:
            await run.io_bound(c, contract.set_status, {"status": to, "reason": ""}, wish.id)
        except Exception as e:  # noqa: BLE001 - said to the moderator
            ui.notify(str(e), type="negative")
            await redraw()
            return
        ui.notify(f"{contract.STATUSES[to]}: {wish.title}", type="positive")

    with ui.element("q-markup-table").props("flat wrap-cells").classes("w-full"):
        with ui.element("thead"), ui.element("tr"):
            for title in ("Wish", "Trust", "Status", ""):
                with ui.element("th").classes("text-left"):
                    ui.label(title)
        with ui.element("tbody"):
            for wish in found:
                with ui.element("tr").mark(f"wishes-moderate-{wish.id}"):
                    with ui.element("td"):
                        ui.link(wish.title, wish_url(wish.id)).classes("text-base")
                        note = f" · {wish.reason}" if wish.reason else ""
                        ui.label(f"{wish.author_name or 'Someone'}, {when(wish.created_at)}{note}").classes(
                            "text-xs opacity-70"
                        )
                    with ui.element("td"):
                        ui.label(number(wish.trust))
                    with ui.element("td"):
                        select = status_select(contract.STATUSES, wish.status, lambda e, w=wish: change(w, e.value))
                        select.props("dense borderless").classes("min-w-28").mark(f"wishes-status-{wish.id}")
                    with ui.element("td"), ui.row().classes("gap-0 no-wrap"):
                        for icon, tip, name, act in (
                            ("comment", "Status and reason", "reason", dialogs.change_status),
                            ("edit", "Edit", "edit", dialogs.write),
                            ("merge", "Merge into another", "merge", dialogs.merge),
                        ):
                            ui.button(icon=icon, on_click=lambda _e, f=act, w=wish: f(w)).props(
                                "flat round dense"
                            ).tooltip(tip).mark(f"wishes-{name}-{wish.id}")


# -- the widget -----------------------------------------------------------------------------------------------


class TopOptions(BaseModel):
    count: int = Field(default=5, ge=1, le=20, description="How many wishes")


@app.widget(
    "top",
    title="Top wishes",
    icon="auto_awesome",
    description="The wishes with the most trust.",
    size=(2, 2),
    options=TopOptions,
)
def top_widget(options: TopOptions) -> None:
    root = ui.column().classes("w-full h-full gap-0 p-2 overflow-auto").mark("wishes-top")

    async def draw() -> None:
        try:
            found = await run.io_bound(q, contract.list_wishes, {"statuses": OPEN, "limit": options.count})
            text = "No wish yet."
        except Exception as e:  # noqa: BLE001 - said in the tile
            found, text = [], str(e)
        if left(root, found):
            return
        root.clear()
        with root:
            if not found:
                ui.label(text).classes("text-sm opacity-60 m-auto text-center")
            for wish in found:
                with (
                    ui.row()
                    .classes("w-full items-center gap-2 no-wrap cursor-pointer")
                    .on("click", lambda _e, i=wish.id: ui.navigate.to(wish_url(i)))
                ):
                    trust_label(wish).classes("min-w-10 text-right").mark(f"wishes-top-trust-{wish.id}")
                    ui.label(wish.title).classes("ellipsis")

    ui.timer(0, draw, once=True)
    follow(draw)
