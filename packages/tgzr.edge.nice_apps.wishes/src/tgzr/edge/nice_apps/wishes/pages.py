"""The wishlist, a wish's page, and the widget."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from inspect import isawaitable
from typing import Any

from nicegui import run, ui
from pydantic import BaseModel, Field
from tgzr.edge.nice_apps.wishes import dialogs
from tgzr.edge.nice_apps.wishes.app import (
    NEEDS,
    app,
    c,
    let_members_discuss,
    points,
    points_status,
    q,
    state,
    upvote,
    wish_context,
)
from tgzr.edge.nice_client.actions import ActionBar
from tgzr.edge.nice_client.context import EntityRef
from tgzr.orgs.modules.wishes import contract

log = logging.getLogger("tgzr.edge.nice_apps.wishes")

COLORS = {
    "proposed": "grey",
    "accepted": "info",
    "planned": "secondary",
    "in_progress": "warning",
    "done": "positive",
    "declined": "negative",
}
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


def follow(redraw: Callable[[], Any]) -> None:
    """Call ``redraw`` when a wish or a vote changed, while the page or the tile shows."""
    seen = {"version": state.version}

    async def check() -> None:
        if seen["version"] != state.version:
            seen["version"] = state.version
            result = redraw()
            if isawaitable(result):
                await result

    ui.timer(0.5, check)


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
    if status.state in ("not_chosen", "unavailable"):
        _message(
            "link_off",
            "Wishes are upvoted with trust: this app needs to connect to a points org. " + status.message,
            "wishes-no-points-org",
        )
        return None
    return board, status.message


def _status_chip(wish: contract.WishRow) -> None:
    ui.badge(contract.STATUSES.get(wish.status, wish.status), color=COLORS.get(wish.status, "grey"), outline=True)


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
                ui.button("Make a wish", icon="add", on_click=self.propose).mark("wishes-new")
            if self.paused:
                ui.label(f"Upvotes are paused. {self.paused}").classes("text-warning").mark("wishes-paused")
            with ui.row().classes("w-full items-center gap-2"):
                find = ui.input(placeholder="Search").props("dense clearable debounce=300").classes("grow")
                find.mark("wishes-search").on_value_change(lambda e: self.set(search=e.value or ""))
                ui.select(SHOWN, value=self.show, on_change=lambda e: self.set(show=e.value)).props("dense").mark(
                    "wishes-show"
                )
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


def _row(wish: contract.WishRow) -> None:
    with (
        ui.item(on_click=lambda: ui.navigate.to(wish_url(wish.id)))
        .props("clickable")
        .classes("w-full")
        .mark(f"wishes-row-{wish.id}")
    ):
        with ui.item_section().props("avatar").classes("items-center min-w-16"):
            ui.label(number(wish.trust)).classes("text-lg" + (" text-primary font-bold" if wish.my_trust else ""))
            ui.label("trust").classes("text-xs opacity-60")
        with ui.item_section():
            ui.item_label(wish.title).classes("text-base")
            people = f" · {wish.people} {'person' if wish.people == 1 else 'people'}" if wish.people else ""
            ui.item_label(f"{wish.author_name or 'Someone'}{people}").props("caption")
        with ui.item_section().props("side"):
            _status_chip(wish)


# -- a wish -------------------------------------------------------------------------------------------------


@app.page("/w/{wish_id}")
async def wish_page(wish_id: str) -> None:
    ready = await _ready()
    if ready is None:
        return
    box = ui.column().classes("w-full max-w-3xl mx-auto gap-3 p-4")

    async def draw() -> None:
        try:
            wish = await run.io_bound(q, contract.get_wish, {"id": wish_id})
        except Exception as e:  # noqa: BLE001 - said in the page
            box.clear()
            with box:
                _message("search_off", str(e), "wishes-error")
            return
        kept = await run.io_bound(q, contract.get_wish, {"id": wish.merged_into}) if wish.merged_into else None
        box.clear()
        with box:
            _wish(wish, kept, *ready)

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

    @dialogs.in_page
    async def merge() -> None:
        into = await dialogs.merge(wish)
        if into:
            ui.navigate.to(wish_url(into))

    ui.button("All wishes", icon="arrow_back", on_click=lambda: ui.navigate.to(app.url("/"))).props("flat dense")
    with ui.row().classes("w-full items-start gap-4 no-wrap"):
        with ui.column().classes("items-center gap-0 min-w-20"):
            ui.label(number(wish.trust)).classes("text-h4").mark("wishes-trust")
            ui.label("trust").classes("text-sm opacity-60")
        with ui.column().classes("grow gap-1"):
            ui.label(wish.title).classes("text-h5").mark("wishes-page-title")
            with ui.row().classes("items-center gap-2"):
                _status_chip(wish)
                ui.label(f"{wish.author_name or 'Someone'}, {wish.created_at.astimezone():%Y-%m-%d}").classes(
                    "text-sm opacity-70"
                )
                _author_trust(wish)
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
            up = ui.button("Upvote", icon="verified", on_click=vote).mark("wishes-upvote")
            up.set_enabled(wish.can_vote and not paused)
            if paused:
                ui.label(f"Upvotes are paused. {paused}").classes("text-sm text-warning")
            elif wish.status == "proposed":
                ui.label("It can be upvoted once a moderator accepts it.").classes("text-sm opacity-70")
        if wish.entity_id:
            ActionBar(wish_context, item=EntityRef(id=wish.entity_id, type=contract.WISH_TYPE, name=wish.title))
        ui.space()
        if wish.can_edit and kept is None:
            ui.button(icon="edit", on_click=lambda: dialogs.write(wish)).props("flat round").mark(
                "wishes-edit"
            ).tooltip("Edit")
        if board.moderator and kept is None:
            ui.button("Status", icon="flag", on_click=lambda: dialogs.change_status(wish)).props("flat").mark(
                "wishes-set-status"
            )
            ui.button("Merge", icon="merge", on_click=merge).props("flat").mark("wishes-merge-open")


def _author_trust(wish: contract.WishRow) -> None:
    """How much trust the author holds, once their points org answers."""
    label = ui.label().classes("text-sm opacity-70").mark("wishes-author-trust")

    async def fill() -> None:
        try:
            scores = await run.io_bound(points.get().scores, [wish.author])
        except Exception as e:  # noqa: BLE001 - a detail: the page is fine without
            log.info("wishes: no trust score: %s", e)
            return
        held = scores.get(wish.author, {}).get(contract.VOTE_KIND)
        if held is not None and held.amount:
            label.set_text(f"has {number(held.amount)} trust")

    ui.timer(0, fill, once=True)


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
                    ui.label(number(wish.trust)).classes("text-primary font-bold min-w-10 text-right")
                    ui.label(wish.title).classes("ellipsis")

    ui.timer(0, draw, once=True)
    follow(draw)
