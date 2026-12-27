"""wishes, org side (needs ``tgzr.orgs.modules.wishes[org]``), V3-D89, wishes.md.

* ``wishes.Wishlist`` (one per org) and ``wishes.Wish``: each gets an entity, made by the module's
  reactions, so Talky's conversations and their access work on wishes like on any entity.
* ``wishes.Vote``: prepared (the wish takes votes, the amount is right), then confirmed with the
  receipt of what the person paid at the points org. The vote's id is the receipt's reference:
  one receipt counts once. A paid vote counts even when the wish was closed in between.
* The rank is the trust spent. Merging a duplicate moves its votes to the wish that is kept.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Boolean, Column, DateTime, Integer, MetaData, String, Table, Text, func, insert, select, update
from tgzr.orgs.contract import NoParams
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.eventstore import AggregateNotFound
from tgzr.orgs.modules.points_client.contract import BAD_RECEIPT
from tgzr.orgs.modules.points_client.server import check_receipt
from tgzr.orgs.org.modules import (
    Attention,
    CommandCtx,
    CommandRejected,
    DefineEntityType,
    EdgeInfo,
    Module,
    ModuleContext,
    NoPayload,
    OrgAggregate,
    Projection,
    QueryCtx,
    ReactionCtx,
    SettingsKey,
    StoredEvent,
    event,
)

from . import contract
from ._version import __version__
from .contract import (
    APP,
    NO_VOTING,
    NOT_OPEN,
    STATUSES,
    VOTE_KIND,
    VOTING,
    WISH_TYPE,
    WISHLIST_TYPE,
    Board,
    ConfirmVote,
    ListParams,
    Merge,
    OpenWishlist,
    PendingVote,
    Place,
    PrepareVote,
    SetStatus,
    Voted,
    VotedParams,
    VoteRow,
    VotesPage,
    VotesParams,
    WishParams,
    WishRow,
    WishText,
)

NICE_CLIENT = "tgzr.edge.nice_client"
PLUGIN = "tgzr.edge.nice_apps.wishes"
PERM_READ = "wishes:read"
PERM_USE = "wishes:use"
PERM_MODERATE = "wishes:moderate"
PERM_ADMIN = "wishes:admin"
PERM_SYSTEM = "wishes:system"  # the module's own reactions
SUPPORTERS = 10  # the names a wish's row carries
WISHLIST_ID = str(uuid.UUID("b6d1f2f4-1f0b-4c56-8a35-6d2f0f9a7e10"))  # one wishlist per org


def edge_requirements(edge: EdgeInfo) -> list[str]:
    """Every member's client gets the Wishes app, at the client's own version (V3-D3)."""
    return [f"{PLUGIN}=={edge.client_version}"] if edge.client_name == NICE_CLIENT else []


module = Module(
    namespace=contract.NAMESPACE,
    version=__version__,
    publisher="platform",
    org_api=">=3.1,<4",
    requires=("entities", "talky", "points_client"),
    description="The org's wishlist: ideas and requests, ranked by the trust members spend on them",
    migrations=Path(__file__).parent / "migrations",
    org_relations=[contract.MODERATOR],
    permissions={
        PERM_READ: {"org": "member"},
        PERM_USE: {"org": "member"},
        PERM_MODERATE: {"org": ["admin", contract.MODERATOR.relation]},
        PERM_ADMIN: {"org": "admin"},
    },
    entity_types=[
        DefineEntityType(name=WISHLIST_TYPE, title="Wishlist", icon="auto_awesome", allowed_parents=["org"]),
        DefineEntityType(name=WISH_TYPE, title="Wish", icon="star", allowed_parents=[WISHLIST_TYPE]),
    ],
    settings=[
        SettingsKey(
            contract.rules_key,
            title="Wishes",
            description="How wishes are upvoted (read on the org root only)",
            read=PERM_READ,
            write=PERM_ADMIN,
            levels="top_level",
        )
    ],
    edge_requirements=edge_requirements,
)


# -- aggregates ------------------------------------------------------------------------------------


class Wishlist(OrgAggregate):
    TOPIC = "wishes.Wishlist"

    Opened = contract.WishlistOpened
    Placed = contract.WishlistPlaced

    @staticmethod
    def create_id(title: str) -> str:
        return WISHLIST_ID

    @event(Opened)
    def __init__(self, title: str) -> None:
        self.title = title
        self.entity_id: str | None = None

    @event(Placed)
    def _place(self, entity_id: str) -> None:
        self.entity_id = entity_id


class Wish(OrgAggregate):
    TOPIC = "wishes.Wish"

    Proposed = contract.WishProposed
    Placed = contract.WishPlaced
    Edited = contract.WishEdited
    StatusChanged = contract.WishStatusChanged
    Merged = contract.WishMerged

    @event(Proposed)
    def __init__(self, title: str, body: str, author: str) -> None:
        self.title, self.body, self.author = title, body, author
        self.status = "proposed"
        self.reason = ""
        self.merged_into: str | None = None
        self.entity_id: str | None = None

    @event(Placed)
    def _place(self, entity_id: str) -> None:
        self.entity_id = entity_id

    @event(Edited)
    def _edit(self, title: str, body: str, by: str) -> None:
        self.title, self.body = title, body

    @event(StatusChanged)
    def _set_status(self, status: str, reason: str, by: str) -> None:
        self.status, self.reason = status, reason

    @event(Merged)
    def _merge(self, into: str, by: str) -> None:
        self.merged_into = into


class Vote(OrgAggregate):
    TOPIC = "wishes.Vote"

    Prepared = contract.VotePrepared
    Confirmed = contract.VoteConfirmed
    Cancelled = contract.VoteCancelled

    @event(Prepared)
    def __init__(self, wish_id: str, member: str, amount: int) -> None:
        self.wish_id, self.member, self.amount = wish_id, member, amount
        self.confirmed = self.cancelled = False

    @event(Confirmed)
    def _confirm(self, wish_id: str, member: str, amount: int) -> None:
        self.confirmed = True

    @event(Cancelled)
    def _cancel(self) -> None:
        self.cancelled = True


module.aggregate(Wishlist, read_permission=PERM_READ)
module.aggregate(Wish, read_permission=PERM_READ)
module.aggregate(Vote, read_permission=PERM_ADMIN)


# -- helpers -----------------------------------------------------------------------------------------


def _member(ctx: CommandCtx | QueryCtx) -> str:
    member = ctx.member_id
    if member is None:
        raise CommandRejected("wishes are for org members, and this caller is not one")
    return member


def _utc(when: datetime) -> datetime:
    """SQLite gives times back without their zone: they are in UTC."""
    return when.replace(tzinfo=UTC) if when.tzinfo is None else when.astimezone(UTC)


def _wishlist(ctx: ModuleContext) -> Wishlist | None:
    try:
        return ctx.load(Wishlist, WISHLIST_ID)
    except AggregateNotFound:
        return None


def _entity_code(title: str, wish_id: str) -> str:
    """What paths and conversations show: the title in short, and enough of the id to be unique."""
    plain = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    words = "-".join(re.findall(r"[a-z0-9]+", plain))
    return f"{words[:40].strip('-') or 'wish'}-{wish_id[:4]}"


def _entity_name(title: str) -> str:
    return title.replace("/", "-")  # an entity's name cannot hold the path's separator


# -- the wishlist and the wishes -----------------------------------------------------------------------


@module.command(contract.open_wishlist, aggregate=Wishlist, permission=PERM_ADMIN)
def open_wishlist(ctx: CommandCtx, payload: OpenWishlist) -> Wishlist:
    if _wishlist(ctx.module) is not None:
        raise CommandRejected("this org's wishlist is already open")
    return Wishlist(title=payload.title)


@module.command(contract.place_wishlist, aggregate=Wishlist, permission=PERM_SYSTEM)
def place_wishlist(ctx: CommandCtx, wishlist: Wishlist, payload: Place) -> None:
    wishlist._place(payload.entity_id)


@module.reaction("wishes.Wishlist.Opened")
def make_wishlist_entity(ctx: ReactionCtx, ev: StoredEvent) -> None:
    entity_id = ctx.dispatch_entity(
        entities.create_entity, {"type": WISHLIST_TYPE, "code": "wishes", "name": _entity_name(ev.data["title"])}
    )
    ctx.dispatch("wishes.Wishlist", "place", Place(entity_id=entity_id), ev.stream_id)


@module.command(contract.propose, aggregate=Wish, permission=PERM_USE)
def propose(ctx: CommandCtx, payload: WishText) -> Wish:
    wishlist = _wishlist(ctx.module)
    if wishlist is None or wishlist.entity_id is None:
        raise CommandRejected("this org has no wishlist yet: an org admin opens it in the Wishes app", reason=NOT_OPEN)
    return Wish(title=payload.title.strip(), body=payload.body.strip(), author=_member(ctx))


@module.command(contract.place_wish, aggregate=Wish, permission=PERM_SYSTEM)
def place_wish(ctx: CommandCtx, wish: Wish, payload: Place) -> None:
    wish._place(payload.entity_id)


@module.reaction("wishes.Wish.Proposed")
def make_wish_entity(ctx: ReactionCtx, ev: StoredEvent) -> None:
    parent = ctx.load(Wishlist, WISHLIST_ID).entity_id
    entity_id = ctx.dispatch_entity(
        entities.create_entity,
        {
            "type": WISH_TYPE,
            "code": _entity_code(ev.data["title"], ev.stream_id),
            "name": _entity_name(ev.data["title"]),
            "parent_id": parent,
        },
    )
    ctx.dispatch("wishes.Wish", "place", Place(entity_id=entity_id), ev.stream_id)


@module.command(contract.edit, aggregate=Wish, permission=PERM_USE)
def edit(ctx: CommandCtx, wish: Wish, payload: WishText) -> None:
    """Its author until it is accepted (people upvote what they read); moderators at any time."""
    member = _member(ctx)
    if not ctx.module.allows(ctx.principal, PERM_MODERATE):
        if wish.author != member:
            raise CommandRejected("only its author and the moderators can edit a wish")
        if wish.status != "proposed":
            raise CommandRejected("this wish was accepted: only the moderators can edit it now")
    title, body = payload.title.strip(), payload.body.strip()
    if (title, body) != (wish.title, wish.body):
        wish._edit(title, body, member)


@module.reaction("wishes.Wish.Edited")
def rename_wish_entity(ctx: ReactionCtx, ev: StoredEvent) -> None:
    wish = ctx.load(Wish, ev.stream_id)
    if wish.entity_id is None:  # its entity is being made
        raise TimeoutError("the wish has no entity yet")  # retried
    ctx.dispatch_entity(
        entities.rename_entity,
        {"code": _entity_code(ev.data["title"], ev.stream_id), "name": _entity_name(ev.data["title"])},
        wish.entity_id,
    )


@module.command(contract.set_status, aggregate=Wish, permission=PERM_MODERATE)
def set_status(ctx: CommandCtx, wish: Wish, payload: SetStatus) -> None:
    if wish.merged_into is not None:
        raise CommandRejected("this wish is a duplicate: change the one it was merged into")
    if payload.status == "declined" and not payload.reason.strip():
        raise CommandRejected("say why the wish is declined: its author and its supporters will read it")
    if (payload.status, payload.reason.strip()) != (wish.status, wish.reason):
        wish._set_status(payload.status, payload.reason.strip(), _member(ctx))


@module.command(contract.merge, aggregate=Wish, permission=PERM_MODERATE)
def merge(ctx: CommandCtx, wish: Wish, payload: Merge) -> None:
    if wish.merged_into is not None:
        raise CommandRejected("this wish was already merged")
    if payload.into == str(wish.id):
        raise CommandRejected("a wish cannot be merged into itself")
    try:
        kept = ctx.load(Wish, payload.into)
    except AggregateNotFound:
        raise CommandRejected("the wish to keep does not exist") from None
    if kept.merged_into is not None:
        raise CommandRejected("the wish to keep is itself a duplicate: choose the one it was merged into")
    wish._merge(payload.into, _member(ctx))


# -- votes -----------------------------------------------------------------------------------------------


@module.command(contract.prepare_vote, aggregate=Vote, permission=PERM_USE)
def prepare_vote(ctx: CommandCtx, payload: PrepareVote) -> Vote:
    member = _member(ctx)
    try:
        wish = ctx.load(Wish, payload.wish_id)
    except AggregateNotFound:
        raise CommandRejected("this wish does not exist") from None
    if wish.merged_into is not None:
        raise CommandRejected("this wish is a duplicate: upvote the one it was merged into", reason=NO_VOTING)
    if wish.status not in VOTING:
        raise CommandRejected(
            "a wish can be upvoted once it is accepted"
            if wish.status == "proposed"
            else f"this wish is {STATUSES[wish.status].lower()}: it can no longer be upvoted",
            reason=NO_VOTING,
        )
    least = ctx.module.settings(contract.rules_key, None).min_vote
    if payload.amount < least:
        raise CommandRejected(f"an upvote takes at least {least} {VOTE_KIND}")
    return Vote(wish_id=payload.wish_id, member=member, amount=payload.amount)


def _own(ctx: CommandCtx, vote: Vote) -> None:
    if vote.member != ctx.member_id:
        raise AggregateNotFound(str(vote.id))  # as an id that does not exist


@module.command(contract.confirm_vote, aggregate=Vote, permission=PERM_USE)
def confirm_vote(ctx: CommandCtx, vote: Vote, payload: ConfirmVote) -> None:
    """Counts what was paid, whatever happened to the wish since: the trust is spent."""
    _own(ctx, vote)
    if vote.confirmed:
        return
    receipt = check_receipt(ctx, payload.receipt)
    if (receipt.app, receipt.reference) != (APP, str(vote.id)):
        raise CommandRejected("this receipt is for something else", reason=BAD_RECEIPT)
    if (receipt.kind, receipt.amount) != (VOTE_KIND, vote.amount):
        raise CommandRejected(f"this vote takes {vote.amount} {VOTE_KIND}", reason=BAD_RECEIPT)
    vote._confirm(vote.wish_id, vote.member, vote.amount)


@module.command(contract.cancel_vote, aggregate=Vote, permission=PERM_USE)
def cancel_vote(ctx: CommandCtx, vote: Vote, payload: NoPayload) -> None:
    _own(ctx, vote)
    if not vote.confirmed and not vote.cancelled:
        vote._cancel()


# -- the read model ----------------------------------------------------------------------------------------

metadata = MetaData()
wishes = Table(
    "wishes_wishes",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("title", String(200), nullable=False),
    Column("body", Text, nullable=False),
    Column("search", Text, nullable=False),
    Column("author", String(64), nullable=False),
    Column("status", String(20), nullable=False, index=True),
    Column("reason", Text, nullable=False),
    Column("merged_into", String(36), nullable=True),
    Column("entity_id", String(36), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("changed_at", DateTime(timezone=True), nullable=False),
)
votes = Table(
    "wishes_votes",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("wish_id", String(36), nullable=False, index=True),
    Column("member", String(64), nullable=False, index=True),
    Column("amount", Integer, nullable=False),
    Column("confirmed", Boolean, nullable=False),
    Column("prepared_at", DateTime(timezone=True), nullable=False),
)


def _text(title: str, body: str) -> str:
    return f"{title}\n{body}".casefold()


class WishesView(Projection):
    name = "wishes.view"
    metadata = metadata
    holds_personal_data = False
    event_types = frozenset(
        {
            "wishes.Wish.Proposed",
            "wishes.Wish.Placed",
            "wishes.Wish.Edited",
            "wishes.Wish.StatusChanged",
            "wishes.Wish.Merged",
            "wishes.Vote.Prepared",
            "wishes.Vote.Confirmed",
            "wishes.Vote.Cancelled",
        }
    )

    def handle(self, conn: Any, ev: StoredEvent) -> None:
        d, wid = ev.data, ev.stream_id
        this = wishes.c.id == wid
        match ev.event_type.removeprefix("wishes."):
            case "Wish.Proposed":
                conn.execute(
                    insert(wishes).values(
                        id=wid,
                        title=d["title"],
                        body=d["body"],
                        search=_text(d["title"], d["body"]),
                        author=d["author"],
                        status="proposed",
                        reason="",
                        created_at=ev.occurred_at,
                        changed_at=ev.occurred_at,
                    )
                )
            case "Wish.Placed":
                conn.execute(update(wishes).where(this).values(entity_id=d["entity_id"]))
            case "Wish.Edited":
                values = {"title": d["title"], "body": d["body"], "search": _text(d["title"], d["body"])}
                conn.execute(update(wishes).where(this).values(**values, changed_at=ev.occurred_at))
            case "Wish.StatusChanged":
                values = {"status": d["status"], "reason": d["reason"], "changed_at": ev.occurred_at}
                conn.execute(update(wishes).where(this).values(**values))
            case "Wish.Merged":
                conn.execute(update(wishes).where(this).values(merged_into=d["into"], changed_at=ev.occurred_at))
                # Duplicates of this one, and its votes, follow it.
                conn.execute(update(wishes).where(wishes.c.merged_into == wid).values(merged_into=d["into"]))
                conn.execute(update(votes).where(votes.c.wish_id == wid).values(wish_id=d["into"]))
            case "Vote.Prepared":
                conn.execute(
                    insert(votes).values(
                        id=wid,
                        wish_id=self._kept(conn, d["wish_id"]),
                        member=d["member"],
                        amount=d["amount"],
                        confirmed=False,
                        prepared_at=ev.occurred_at,
                    )
                )
            case "Vote.Confirmed":
                known = conn.execute(update(votes).where(votes.c.id == wid).values(confirmed=True)).rowcount
                if not known:  # cancelled, then paid after all
                    conn.execute(
                        insert(votes).values(
                            id=wid,
                            wish_id=self._kept(conn, d["wish_id"]),
                            member=d["member"],
                            amount=d["amount"],
                            confirmed=True,
                            prepared_at=ev.occurred_at,
                        )
                    )
            case "Vote.Cancelled":
                conn.execute(votes.delete().where(votes.c.id == wid))
            case _:
                pass

    @staticmethod
    def _kept(conn: Any, wish_id: str) -> str:
        into = conn.execute(select(wishes.c.merged_into).where(wishes.c.id == wish_id)).scalar_one_or_none()
        return into or wish_id


module.projection(WishesView())


# -- queries --------------------------------------------------------------------------------------------------


def _proposed(ctx: QueryCtx) -> int:
    waiting = select(func.count()).where(wishes.c.status == "proposed", wishes.c.merged_into.is_(None))
    return int(ctx.conn.execute(waiting.select_from(wishes)).scalar_one())


@module.query(contract.board, permission=PERM_READ)
def board(ctx: QueryCtx, params: NoParams) -> Board:
    wishlist = _wishlist(ctx.module)
    return Board(
        open=wishlist is not None and wishlist.entity_id is not None,
        title=wishlist.title if wishlist else "",
        entity_id=wishlist.entity_id if wishlist else None,
        can_open=ctx.module.allows(ctx.principal, PERM_ADMIN),
        moderator=ctx.module.allows(ctx.principal, PERM_MODERATE),
        min_vote=ctx.module.settings(contract.rules_key, None, conn=ctx.conn).min_vote,
        proposed=_proposed(ctx),
    )


def _supporters(ctx: QueryCtx, wish_ids: list[str]) -> dict[str, list[str]]:
    """The members who spent trust on each wish last, the latest first."""
    last = func.max(votes.c.prepared_at)
    found: dict[str, list[str]] = {}
    for r in ctx.conn.execute(
        select(votes.c.wish_id, votes.c.member)
        .where(votes.c.confirmed, votes.c.wish_id.in_(wish_ids))
        .group_by(votes.c.wish_id, votes.c.member)
        .order_by(last.desc(), votes.c.member)
    ):
        members = found.setdefault(r.wish_id, [])
        if len(members) < SUPPORTERS:
            members.append(r.member)
    return found


def _rows(ctx: QueryCtx, *where: Any, sort: str = "top", limit: int = 500) -> list[WishRow]:
    me, moderator = ctx.member_id, ctx.module.allows(ctx.principal, PERM_MODERATE)
    counted = (
        select(
            votes.c.wish_id,
            func.sum(votes.c.amount).label("trust"),
            func.count(votes.c.member.distinct()).label("people"),
        )
        .where(votes.c.confirmed)
        .group_by(votes.c.wish_id)
        .subquery()
    )
    trust = func.coalesce(counted.c.trust, 0)
    order = (trust.desc(), wishes.c.created_at.desc()) if sort == "top" else (wishes.c.created_at.desc(),)
    rows = ctx.conn.execute(
        select(wishes, trust.label("trust"), func.coalesce(counted.c.people, 0).label("people"))
        .outerjoin(counted, counted.c.wish_id == wishes.c.id)
        .where(*where)
        .order_by(*order, wishes.c.id)
        .limit(limit)
    ).all()
    supporters = _supporters(ctx, [r.id for r in rows if r.people])
    names = ctx.module.member_names([*(r.author for r in rows), *(m for ms in supporters.values() for m in ms)])
    mine = {
        r.wish_id: r.trust
        for r in ctx.conn.execute(
            select(votes.c.wish_id, func.sum(votes.c.amount).label("trust"))
            .where(votes.c.confirmed, votes.c.member == (me or ""))
            .group_by(votes.c.wish_id)
        )
    }
    return [
        WishRow(
            id=r.id,
            title=r.title,
            body=r.body,
            author=r.author,
            author_name=names.get(r.author, ""),
            mine=r.author == me,
            status=r.status,
            reason=r.reason,
            trust=r.trust,
            people=r.people,
            supporters=[names[m] for m in supporters.get(r.id, []) if m in names],
            my_trust=mine.get(r.id, 0),
            can_vote=r.status in VOTING and r.merged_into is None,
            can_edit=moderator or (r.author == me and r.status == "proposed"),
            merged_into=r.merged_into,
            entity_id=r.entity_id,
            created_at=_utc(r.created_at),
            changed_at=_utc(r.changed_at),
        )
        for r in rows
    ]


@module.query(contract.list_wishes, permission=PERM_READ)
def list_wishes(ctx: QueryCtx, params: ListParams) -> list[WishRow]:
    """The wishes, without the duplicates that were merged."""
    where: list[Any] = [wishes.c.merged_into.is_(None)]
    if params.statuses:
        where.append(wishes.c.status.in_(params.statuses))
    if params.mine:
        where.append(wishes.c.author == (ctx.member_id or ""))
    where += [wishes.c.search.contains(w, autoescape=True) for w in params.search.casefold().split()]
    return _rows(ctx, *where, sort=params.sort, limit=params.limit)


@module.query(contract.get_wish, permission=PERM_READ)
def get_wish(ctx: QueryCtx, params: WishParams) -> WishRow:
    found = _rows(ctx, wishes.c.id == params.id)
    if not found:
        raise AggregateNotFound(params.id)
    return found[0]


@module.query(contract.votes, permission=PERM_READ)
def list_votes(ctx: QueryCtx, params: VotesParams) -> VotesPage:
    """Who spent trust on a wish, the latest first (its merged duplicates' votes too)."""
    rows = ctx.conn.execute(
        select(votes)
        .where(votes.c.confirmed, votes.c.wish_id == params.wish_id)
        .order_by(votes.c.prepared_at.desc(), votes.c.id)
        .offset(params.skip)
        .limit(params.limit + 1)
    ).all()
    page = rows[: params.limit]
    names = ctx.module.member_names(r.member for r in page)
    return VotesPage(
        votes=[
            VoteRow(id=r.id, member=r.member, name=names.get(r.member, ""), amount=r.amount, at=_utc(r.prepared_at))
            for r in page
        ],
        more=len(rows) > params.limit,
    )


@module.query(contract.voted, permission=PERM_USE)
def voted(ctx: QueryCtx, params: VotedParams) -> dict[str, Voted]:
    """The wishes behind the caller's own votes: what their payments were for."""
    stmt = (
        select(votes.c.id, votes.c.wish_id, wishes.c.title)
        .join(wishes, wishes.c.id == votes.c.wish_id)
        .where(votes.c.member == (ctx.member_id or ""), votes.c.id.in_(params.votes))
    )
    return {r.id: Voted(wish_id=r.wish_id, title=r.title) for r in ctx.conn.execute(stmt)}


@module.query(contract.pending_votes, permission=PERM_USE)
def pending_votes(ctx: QueryCtx, params: NoParams) -> list[PendingVote]:
    """The caller's votes not confirmed yet: paid ones only need their receipt."""
    stmt = (
        select(votes.c.id, votes.c.wish_id, votes.c.amount, wishes.c.title)
        .join(wishes, wishes.c.id == votes.c.wish_id)
        .where(votes.c.member == (ctx.member_id or ""), votes.c.confirmed.is_(False))
        .order_by(votes.c.prepared_at)
    )
    return [PendingVote(id=r.id, wish_id=r.wish_id, title=r.title, amount=r.amount) for r in ctx.conn.execute(stmt)]


def attention(ctx: QueryCtx) -> Attention:
    """The bell and the desktop badge: for moderators, the wishes waiting to be accepted."""
    n = _proposed(ctx) if ctx.module.allows(ctx.principal, PERM_MODERATE) else 0
    text = f"{n} new {'wish' if n == 1 else 'wishes'} to accept or decline" if n else ""
    return Attention(count=n, text=text, page="/moderation")


module.attention = attention

__all__ = ["WISHLIST_ID", "module"]
