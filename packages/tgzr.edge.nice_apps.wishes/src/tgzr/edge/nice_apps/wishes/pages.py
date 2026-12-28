"""The wishlists, a wish's page, and the widget."""

from __future__ import annotations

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
    lists,
    points_status,
    q,
    state,
    upvote,
    wish_context,
)
from tgzr.edge.nice_apps.wishes.look import face, merged_statuses, read_pictures, status_chip, status_select
from tgzr.edge.nice_client.actions import ActionBar
from tgzr.edge.nice_client.context import EntityRef
from tgzr.orgs.modules.wishes import contract

log = logging.getLogger("tgzr.edge.nice_apps.wishes")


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


async def _ready() -> tuple[contract.Wishlists, str] | None:
    """The wishlists, and why voting is paused ("": it is not); None when the page said why it stops."""
    if not await app.modules_available(NEEDS):
        return None
    try:
        status = await run.io_bound(points_status)
        found = await run.io_bound(lists)
    except Exception as e:  # noqa: BLE001 - said in the page
        _message("cloud_off", str(e), "wishes-error")
        return None
    if status is None or found is None:  # the page was left meanwhile
        return None
    if status.state in ("not_chosen", "unavailable"):
        _message(
            "link_off",
            "Wishes are upvoted with trust: this app needs to connect to a points org. " + status.message,
            "wishes-no-points-org",
        )
        return None
    return found, status.message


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
            found, paused = ready
            if found.lists:
                await WishList(found, paused, draw).build()
            else:
                _no_list(found, draw)

    await draw()


async def _new_wishlist(found: contract.Wishlists, redraw: Callable[[], Any]) -> None:
    created = await dialogs.new_wishlist(found.groups)
    if created:
        state.wishlist = created
        await redraw()


def _no_list(found: contract.Wishlists, redraw: Callable[[], Any]) -> None:
    if not found.can_create:
        _message("auto_awesome", "There is no wishlist for you here yet. An org admin can create one.", "wishes-none")
        return
    with ui.card().classes("w-full max-w-xl mx-auto mt-8 gap-2 p-6").mark("wishes-create"):
        ui.label("Create a wishlist").classes("text-h6")
        ui.label("Members propose wishes and discuss them; you and the moderators accept them, then trust ranks them.")
        ui.button("Create", icon="auto_awesome", on_click=lambda: _new_wishlist(found, redraw)).mark(
            "wishes-create-send"
        )


class WishList:
    """One wishlist, or all of them together."""

    def __init__(self, found: contract.Wishlists, paused: str, redraw: Callable[[], Any]) -> None:
        self.found, self.paused, self.redraw = found, paused, redraw
        self.show, self.sort, self.search, self.mine = "open", "top", "", False

    @property
    def several(self) -> bool:
        return len(self.found.lists) > 1

    @property
    def shown(self) -> list[contract.Wishlist]:
        return [w for w in self.found.lists if state.wishlist in ("", w.id)]

    async def build(self) -> None:
        with ui.column().classes("w-full max-w-4xl mx-auto gap-3 p-4"):
            with ui.row().classes("w-full items-center gap-2"):
                if self.several:
                    choices = {"": "All wishlists", **{w.id: w.title for w in self.found.lists}}
                    choose = ui.select(choices, value=state.wishlist, on_change=lambda e: self.choose(e.value))
                    choose.props("dense borderless").classes("text-h5").mark("wishes-choose-list")
                else:
                    ui.label(self.found.lists[0].title).classes("text-h5")
                if self.found.can_create:
                    new = ui.button(icon="playlist_add", on_click=lambda: _new_wishlist(self.found, self.redraw))
                    new.props("flat round dense").tooltip("New wishlist").mark("wishes-new-list")
                ui.space()
                if any(w.moderator for w in self.found.lists):
                    _moderation_button(sum(w.waiting for w in self.found.lists if w.moderator))
                make = ui.button("Make a wish", icon="add", on_click=self.propose).mark("wishes-new")
                make.set_enabled(any(w.can_wish for w in self.shown))
            if self.paused:
                ui.label(f"Upvotes are paused. {self.paused}").classes("text-warning").mark("wishes-paused")
            with ui.row().classes("w-full items-center gap-2"):
                find = ui.input(placeholder="Search").props("dense clearable debounce=300").classes("grow")
                find.mark("wishes-search").on_value_change(lambda e: self.set(search=e.value or ""))
                status_select(
                    merged_statuses(self.shown),
                    self.show,
                    lambda e: self.set(show=e.value),
                    before={"open": "Open"},
                    after={"all": "All"},
                ).props("dense").mark("wishes-show")
                ui.toggle({"top": "Top", "new": "New"}, value=self.sort, on_change=lambda e: self.set(sort=e.value))
                ui.checkbox("Mine", on_change=lambda e: self.set(mine=e.value)).mark("wishes-mine")
            self.rows = ui.list().props("separator").classes("w-full").mark("wishes-list")
        await self.draw()
        follow(self.draw)

    async def choose(self, wishlist: str) -> None:
        state.wishlist = wishlist
        await self.redraw()

    async def set(self, **changes: Any) -> None:
        for k, v in changes.items():
            setattr(self, k, v)
        await self.draw()

    async def draw(self) -> None:
        params = {"wishlist": state.wishlist, "search": self.search, "mine": self.mine, "sort": self.sort}
        params |= {"show": self.show} if self.show in ("open", "all") else {"statuses": [self.show]}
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
                _row(wish, name_list=len(self.shown) > 1)

    async def propose(self) -> None:
        wish = await dialogs.write(
            on_similar=lambda i: ui.navigate.to(wish_url(i)),
            wishlists=[w for w in self.shown if w.can_wish],
            wishlist=state.wishlist,
        )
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


def _row(wish: contract.WishRow, *, name_list: bool) -> None:
    """``name_list``: say which wishlist it is in."""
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
                if name_list:
                    ui.label(wish.wishlist_title).classes("font-medium").mark(f"wishes-list-of-{wish.id}")
                    ui.label("·")
                ui.label(wish.author_name or "Someone")
                if wish.people:
                    ui.label("·")
                    _people(wish)
        with ui.item_section().props("side"):
            status_chip(wish)


def _no_vote(wish: contract.WishRow, paused: str) -> str:
    """Why the wish cannot be upvoted now; empty when it can."""
    if paused:
        return f"Upvotes are paused. {paused}"
    if wish.can_vote:
        return ""
    if wish.waiting:
        return "It can be upvoted once a moderator accepts it"
    return f"It is {wish.status_label.lower()}: it cannot be upvoted"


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


def _wish(wish: contract.WishRow, kept: contract.WishRow | None, found: contract.Wishlists, paused: str) -> None:
    of_list = next((w for w in found.lists if w.id == wish.wishlist), None)

    @dialogs.in_page
    async def vote() -> None:
        try:
            if await upvote(wish, of_list.min_vote if of_list is not None else 1):
                ui.notify("Thank you, your trust counts.", type="positive")
        except Exception as e:  # noqa: BLE001 - paid: it is confirmed at the next connection
            ui.notify(f"Your vote will be counted later: {e}", type="warning")

    ui.button(
        wish.wishlist_title if len(found.lists) > 1 else "All wishes",
        icon="arrow_back",
        on_click=lambda: ui.navigate.to(app.url("/")),
    ).props("flat dense no-caps").mark("wishes-back")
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
                status_chip(wish)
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
        self.wanted = self.PAGE
        self.votes: list[contract.VoteRow] = []
        self.more = False

    def read(self) -> None:
        """Blocking: the first ``wanted``. The page may be reading them too: the last asked wins."""
        wanted, found, more = self.wanted, list[contract.VoteRow](), True
        while more and len(found) < wanted:
            limit = min(wanted - len(found), 200)
            page = q(contract.votes, {"wish_id": self.wish_id, "skip": len(found), "limit": limit})
            found, more = [*found, *page.votes], page.more
        read_pictures([v.member for v in found])
        if wanted == self.wanted:
            self.votes, self.more = found, more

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
        self.wanted += self.PAGE
        await run.io_bound(self.read)
        self.draw()


# -- moderation ---------------------------------------------------------------------------------------------


@app.page("/moderation", title="Moderation")
async def moderation_page() -> None:
    """For the moderators: every wish of a status, and changing it from the table."""
    ready = await _ready()
    if ready is None:
        return
    mine = [w for w in ready[0].lists if w.moderator]
    if not mine:
        _message("lock", "Only the moderators of a wishlist come here.", "wishes-not-moderator")
        return
    with ui.column().classes("w-full max-w-5xl mx-auto gap-3 p-4"):
        ui.button("All wishes", icon="arrow_back", on_click=lambda: ui.navigate.to(app.url("/"))).props("flat dense")
        with ui.row().classes("w-full items-center gap-4"):
            ui.label("Moderation").classes("text-h5")
            ui.space()
            if len(mine) > 1:
                of_list = ui.select({"": "All", **{w.id: w.title for w in mine}}, value="", label="Wishlist")
                of_list.classes("min-w-36").mark("wishes-moderation-list").on_value_change(lambda _e: draw())
            show = status_select(
                merged_statuses(mine), "waiting", label="Show", before={"waiting": "New"}, after={"all": "All"}
            )
            show.classes("min-w-36").mark("wishes-moderation-show")
        box = ui.column().classes("w-full").mark("wishes-moderation")

    async def draw() -> None:
        params = {"moderated": True, "limit": 500, "wishlist": of_list.value if len(mine) > 1 else ""}
        params |= {"show": show.value} if show.value in ("waiting", "all") else {"statuses": [show.value]}
        try:
            found = await run.io_bound(q, contract.list_wishes, params)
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
                text = "Nothing waits for you." if show.value == "waiting" else "No wish here."
                ui.label(text).classes("opacity-60 p-4").mark("wishes-moderation-empty")
                return
            _moderation_table(found, {w.id: w for w in mine}, draw)

    show.on_value_change(draw)
    await draw()
    follow(draw)


def _moderation_table(
    found: list[contract.WishRow], lists: dict[str, contract.Wishlist], redraw: Callable[[], Any]
) -> None:
    def statuses(wish: contract.WishRow) -> list[contract.WishStatus]:
        return lists[wish.wishlist].statuses if wish.wishlist in lists else []

    @dialogs.in_page
    async def change(wish: contract.WishRow, to: str) -> None:
        status = next((s for s in statuses(wish) if s.code == to), None)
        if status is None:
            return
        if status.needs_reason:
            if await dialogs.change_status(wish, statuses(wish), to) is None:
                await redraw()  # the status it still has
            return
        try:
            await run.io_bound(c, contract.set_status, {"status": to, "reason": ""}, wish.id)
        except Exception as e:  # noqa: BLE001 - said to the moderator
            ui.notify(str(e), type="negative")
            await redraw()
            return
        ui.notify(f"{status.label}: {wish.title}", type="positive")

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
                        where = f"{wish.wishlist_title} · " if len(lists) > 1 else ""
                        ui.label(f"{where}{wish.author_name or 'Someone'}, {when(wish.created_at)}{note}").classes(
                            "text-xs opacity-70"
                        )
                    with ui.element("td"):
                        ui.label(number(wish.trust))
                    with ui.element("td"):
                        select = status_select(statuses(wish), wish.status, lambda e, w=wish: change(w, e.value))
                        select.props("dense borderless").classes("min-w-28").mark(f"wishes-status-{wish.id}")
                    with ui.element("td"), ui.row().classes("gap-0 no-wrap"):
                        for icon, tip, name, act in (
                            ("comment", "Status and reason", "reason", lambda w: dialogs.change_status(w, statuses(w))),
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
    description="The wishes with the most trust, in all your wishlists.",
    size=(2, 2),
    options=TopOptions,
)
def top_widget(options: TopOptions) -> None:
    root = ui.column().classes("w-full h-full gap-0 p-2 overflow-auto").mark("wishes-top")

    async def draw() -> None:
        try:
            found = await run.io_bound(q, contract.list_wishes, {"show": "open", "limit": options.count})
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
