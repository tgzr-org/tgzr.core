"""The ``NiceApp``, its state, and the calls to the org (all blocking unless async).

An upvote is prepared in the org, paid in the points org (the ``PointsService`` asks the person),
then confirmed with the receipt. One that was paid and not confirmed (the client was closed, the
org did not answer) is confirmed at the next connection: :func:`confirm_paid`.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from nicegui import run
from tgzr.edge.nice_apps.points.service import PointsService, Spending
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.host import Host
from tgzr.orgs.contract.builtins import access, entities
from tgzr.orgs.modules.points_client.contract import Status
from tgzr.orgs.modules.wishes import contract

log = logging.getLogger("tgzr.edge.nice_apps.wishes")

NEEDS = ["wishes"]

app = NiceApp(
    "wishes",
    title="Wishes",
    description="What people wish for: propose, discuss, and upvote with your trust.",
    icon="auto_awesome",
    client_api=">=4,<5",
)
# Where other packages' actions on a wish show (V3-D58): part of this app's API.
wish_context = app.action_context(
    "wish",
    kind="toolbar",
    item=EntityRef,
    title="A wish",
    description="The toolbar of a wish's page; the item is the wish's entity",
)
host = app.require(Host)
points = app.require(PointsService)


class State:
    """Process-wide state (one client process serves one user)."""

    def __init__(self) -> None:
        self.version = 0  # moves when a wish or a vote changed: pages follow it
        self.position = 0  # the last change known: what is read next includes it
        self.wishlist = ""  # the list shown last, among several; empty: all of them

    def changed(self, position: int) -> None:
        self.position = max(self.position, position)
        self.version += 1


state = State()


def q(ref: Any, params: Any = None) -> Any:
    s = app.context.session
    if s is None:
        raise RuntimeError("Sign in to your org first.")
    return s.q(ref, params or {}, min_position=state.position or None)


def c(ref: Any, payload: Any = None, aggregate_id: str | None = None) -> str:
    s = app.context.session
    if s is None:
        raise RuntimeError("Sign in to your org first.")
    done = s.c(ref, payload or {}, aggregate_id=aggregate_id) if aggregate_id else s.c(ref, payload or {})
    state.changed(done.position)
    return done.aggregate_id


def points_status() -> Status:
    return points.get().status()


# -- the wishlist ---------------------------------------------------------------------------------


def create_wishlist(title: str, everyone: bool, group: str | None) -> str:
    """A wishlist is an entity in ``group`` (None: the org's first one, created here too).
    ``everyone``: every member may propose in it and write in its conversations; else those who may
    write in the group, and those who are given access to it in the Access app."""
    title = " ".join(title.replace("/", "-").split()) or "Wishes"
    code = "-".join(re.findall(r"[a-z0-9]+", title.lower()))[:40] or "wishes"
    if group is None:
        group = c(entities.create_entity, {"type": contract.GROUP_TYPE, "code": "wishlists", "name": "Wishlists"})
    entity = {"type": contract.WISHLIST_TYPE, "code": code, "name": title, "parent_id": group}
    entity_id = c(entities.create_entity, entity)
    if everyone:
        c(access.grant, {"object": f"entity:{entity_id}", "relation": "contributor", "subject": "org:self#member"})
    return entity_id


def lists() -> contract.Wishlists:
    """The wishlists the user may read. The one shown last may be gone, or not theirs to read."""
    found = q(contract.wishlists)
    if state.wishlist not in {w.id for w in found.lists}:
        state.wishlist = ""
    return found


WORD = re.compile(r"\w{3,}")


def similar(text: str, wishes: list[contract.WishRow], limit: int = 4) -> list[contract.WishRow]:
    """The wishes that share the most words with ``text``: maybe the same idea."""
    words = {w.casefold() for w in WORD.findall(text)}

    def shared(w: contract.WishRow) -> int:
        title = {x.casefold() for x in WORD.findall(w.title)}
        return 2 * len(words & title) + len(words & ({x.casefold() for x in WORD.findall(w.body)} - title))

    scored = [(shared(w), w) for w in wishes]
    return [w for n, w in sorted(scored, key=lambda x: -x[0]) if n >= 2][:limit]


# -- votes ---------------------------------------------------------------------------------------------


async def upvote(wish: contract.WishRow, minimum: int) -> bool:
    paid = await points.get().pay(
        contract.VOTE_KIND,
        app=contract.APP,
        what=f"Upvote “{wish.title}”",
        minimum=minimum,
        prepare=lambda amount: c(contract.prepare_vote, {"wish_id": wish.id, "amount": amount}),
        cancel=lambda vote: _cancel(vote),
    )
    if paid is None:
        return False
    if paid.receipt is not None:
        await run.io_bound(c, contract.confirm_vote, {"receipt": paid.receipt}, paid.reference)
    else:
        await run.io_bound(confirm_paid)
    return True


def _cancel(vote: str) -> None:
    c(contract.cancel_vote, {}, vote)


def confirm_paid() -> int:
    """Confirm the votes that were paid and not counted yet; how many."""
    done = 0
    for vote in q(contract.pending_votes):
        try:
            receipt = points.get().receipt(vote.id)
            if receipt is not None:
                c(contract.confirm_vote, {"receipt": receipt}, vote.id)
                done += 1
        except Exception as e:  # noqa: BLE001 - tried again at the next connection
            log.info("wishes: the vote %s is not confirmed yet: %s", vote.id, e)
    return done


def _what_was_paid(references: list[str]) -> dict[str, Spending]:
    """For the history of Boost & Trust: a vote's id is its payment's reference."""
    found = q(contract.voted, {"votes": references[:200]})
    return {vote: Spending(w.title, app.url(f"/w/{w.wish_id}")) for vote, w in found.items()}


@app.startup
def _explain() -> None:
    points.get().explain(contract.APP, _what_was_paid)


@app.connect
async def _connected() -> None:
    try:
        if not await app.missing_modules(NEEDS):
            await run.io_bound(confirm_paid)
    except Exception as e:  # noqa: BLE001 - signed out, or the org does not answer: next time
        log.info("wishes: paid votes not checked: %s", e)


# -- what changed ----------------------------------------------------------------------------------------


def _news(events: list[Any]) -> list[tuple[str, str]]:
    """Notifications: the wishes the user proposed or upvoted, changed by someone else."""
    me = app.context.session.profile().member if app.context.session else None
    found = []
    for ev in events:
        if ev.event_type != "wishes.Wish.StatusChanged" or ev.data["by"] == me:
            continue
        wish = q(contract.get_wish, {"id": ev.stream_id})
        if wish.mine or wish.my_trust:
            found.append((wish.title, wish.status_label + (f": {wish.reason}" if wish.reason else "")))
    return found


@app.on_org_events("wishes.Wish", "wishes.Vote", debounce=0.3)
async def _changed(events: list[Any]) -> None:
    state.changed(max((ev.position for ev in events), default=0))
    try:
        for title, text in await run.io_bound(_news, events):
            host.get().notify(title, text)
    except Exception as e:  # noqa: BLE001 - no window to notify: the pages show it
        log.info("wishes: no notification: %s", e)
