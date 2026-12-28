"""wishes, org side (needs ``tgzr.orgs.modules.wishes[org]``), V3-D89, wishes.md.

* A **wishlist** is an entity (type ``wishlist``) and nothing else: created in the app or in the
  Entity Browser, with its own access, settings and statuses. Wishlists are in a group (type
  ``wishlists``, at the top of the tree), whose access and settings go for all of them.
* ``wishes.Wish``: its text, its author, and why it has its status. It gets an entity under its
  wishlist, made by the module's reactions, so Talky's conversations, access and collections work
  on wishes like on any entity.
* The **status** is the entity's (the ``status`` module's schemes). ``set_status`` asks for one with
  a reason, a reaction gives it to the entity, and another follows the entity: the same happens
  when someone changes it on the entity itself.
* ``wishes.Vote``: prepared (the wish takes votes, the amount is right), then confirmed with the
  receipt of what the person paid at the points org. The vote's id is the receipt's reference:
  one receipt counts once. A paid vote counts even when the wish was closed in between.
* The rank is the trust spent. Merging a duplicate moves its votes to the wish that is kept.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    and_,
    false,
    func,
    insert,
    or_,
    select,
    update,
)
from tgzr.orgs.contract import NoParams
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.eventstore import AggregateNotFound, EventFilter
from tgzr.orgs.modules.points_client.contract import BAD_RECEIPT
from tgzr.orgs.modules.points_client.server import check_receipt
from tgzr.orgs.modules.status.contract import StatusDef, StatusMeaning
from tgzr.orgs.modules.status.server import SchemeProvider, scheme_of
from tgzr.orgs.org.builtin.entities import ancestors, tree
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
    GROUP_TYPE,
    NO_VOTING,
    NO_WISHLIST,
    VOTE_KIND,
    WISH_TYPE,
    WISHLIST_TYPE,
    ConfirmVote,
    FollowStatus,
    ListParams,
    Merge,
    PendingVote,
    Place,
    PrepareVote,
    ProposeWish,
    SetStatus,
    Voted,
    VotedParams,
    VoteRow,
    VotesPage,
    VotesParams,
    Wishlist,
    WishlistGroup,
    Wishlists,
    WishParams,
    WishRow,
    WishStatus,
    WishText,
)

NICE_CLIENT = "tgzr.edge.nice_client"
PLUGIN = "tgzr.edge.nice_apps.wishes"
PERM_READ = "wishes:read"
PERM_USE = "wishes:use"
PERM_WISH = "wishes:wish"  # on a wishlist: propose in it
PERM_MODERATE = "wishes:moderate"
PERM_ADMIN = "wishes:admin"
PERM_SYSTEM = "wishes:system"  # the module's own reactions
SUPPORTERS = 10  # the names a wish's row carries
READS = ("wishes.view", "entities.tree", "settings.values")  # what the queries read


def _s(code: str, label: str, color: str, meaning: StatusMeaning) -> StatusDef:
    return StatusDef(code=code, label=label, color=color, meaning=meaning)


STATUSES = SchemeProvider(
    contract.SCHEME,
    "Wishes",
    (
        _s("proposed", "Proposed", "grey", "waiting"),
        _s("accepted", "Accepted", "light-blue", "not_started"),
        _s("planned", "Planned", "deep-purple-4", "not_started"),
        _s("in_progress", "In progress", "orange", "in_progress"),
        _s("done", "Done", "green", "done"),
        _s("declined", "Declined", "red", "omitted"),
    ),
    description="From an idea to done, or declined",
    default_for=(WISH_TYPE,),
)


def edge_requirements(edge: EdgeInfo) -> list[str]:
    """Every member's client gets the Wishes app, at the client's own version (V3-D3)."""
    return [f"{PLUGIN}=={edge.client_version}"] if edge.client_name == NICE_CLIENT else []


module = Module(
    namespace=contract.NAMESPACE,
    version=__version__,
    publisher="platform",
    org_api=">=3.1,<4",
    requires=("entities", "status", "talky", "points_client"),
    description="The org's wishlists: ideas and requests, ranked by the trust members spend on them",
    migrations=Path(__file__).parent / "migrations",
    org_relations=[contract.MODERATOR],
    permissions={
        PERM_READ: {"org": "member"},
        PERM_USE: {"org": "member"},
        PERM_WISH: {"entity": "contributor"},
        PERM_MODERATE: {"org": ["admin", contract.MODERATOR.relation], "entity": "editor"},
        PERM_ADMIN: {"org": "admin"},
    },
    entity_types=[
        DefineEntityType(name=GROUP_TYPE, title="Wishlists", icon="auto_awesome_motion", allowed_parents=["org"]),
        DefineEntityType(name=WISHLIST_TYPE, title="Wishlist", icon="auto_awesome", allowed_parents=[GROUP_TYPE]),
        DefineEntityType(name=WISH_TYPE, title="Wish", icon="star", allowed_parents=[WISHLIST_TYPE]),
    ],
    settings=[
        SettingsKey(
            contract.rules_key,
            title="Wishes",
            description="How wishes are upvoted, in a wishlist or in all those of a group",
            read=PERM_READ,
            write=PERM_ADMIN,
        )
    ],
    contributes={"status.schemes": [STATUSES]},
    edge_requirements=edge_requirements,
)


# -- aggregates ------------------------------------------------------------------------------------


class Wish(OrgAggregate):
    TOPIC = "wishes.Wish"

    Proposed = contract.WishProposed
    Placed = contract.WishPlaced
    Edited = contract.WishEdited
    StatusAsked = contract.WishStatusAsked
    StatusChanged = contract.WishStatusChanged
    Merged = contract.WishMerged

    @event(Proposed)
    def __init__(self, title: str, body: str, author: str, wishlist: str) -> None:
        self.title, self.body, self.author = title, body, author
        self.wishlist = wishlist  # where it was proposed; it may move since: its entity's parent
        self.status = ""  # until its entity is there
        self.reason = ""
        self.asked = ("", "", "")  # a status, why, and by whom
        self.merged_into: str | None = None
        self.entity_id: str | None = None

    @event(Placed)
    def _place(self, entity_id: str, status: str) -> None:
        self.entity_id, self.status = entity_id, status

    @event(Edited)
    def _edit(self, title: str, body: str, by: str) -> None:
        self.title, self.body = title, body

    @event(StatusAsked)
    def _ask_status(self, status: str, reason: str, by: str) -> None:
        self.asked = (status, reason, by)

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


def _object(entity_id: str) -> str:
    return f"entity:{entity_id}"


def _archived(entity_id: Any) -> Any:
    """An entity is archived, or something above it is."""
    above = tree.alias("above")
    return (
        select(above.c.id)
        .join(ancestors, ancestors.c.ancestor_id == above.c.id)
        .where(ancestors.c.descendant_id == entity_id, above.c.archived)
        .correlate(tree)
        .exists()
    )


def _place_of(ctx: ModuleContext, wish: Wish) -> Any:
    """Where the wish is now: ``wishlist`` and ``archived`` (it, its wishlist or their group)."""
    with ctx.read_connection() as conn:
        found = conn.execute(
            select(tree.c.parent_id.label("wishlist"), _archived(tree.c.id).label("archived")).where(
                tree.c.id == wish.entity_id
            )
        ).first()
    if found is None:
        raise CommandRejected("this wish is being created: try again in a moment")
    return found


def _statuses(ctx: ModuleContext, wishlist: str, rules: contract.WishRules, conn: Any = None) -> list[WishStatus]:
    """The statuses of a wishlist's wishes, in order; empty when their scheme is not installed."""
    scheme = scheme_of(ctx, WISH_TYPE, wishlist, conn=conn)
    return [
        WishStatus(
            code=s.code,
            label=s.label,
            color=s.color,
            over=s.meaning in ("done", "omitted"),
            needs_reason=s.meaning == "omitted",
            votes=s.code in rules.voting,
        )
        for s in (scheme.statuses if scheme is not None else ())
    ]


def _moderates(ctx: CommandCtx | QueryCtx, wishlist: str) -> bool:
    """The moderators of every wishlist, and the editors of this one."""
    return ctx.module.allows(ctx.principal, PERM_MODERATE) or ctx.module.allows(
        ctx.principal, PERM_MODERATE, _object(wishlist)
    )


def _may_read(ctx: CommandCtx | QueryCtx, wishlist: str) -> bool:
    return ctx.module.allows(ctx.principal, "entities:read", _object(wishlist))


def _load_wish(ctx: CommandCtx, wish_id: str, unknown: str) -> tuple[Wish, Any]:
    """A wish the caller may read, and its place."""
    try:
        wish = ctx.load(Wish, wish_id)
    except AggregateNotFound:
        raise CommandRejected(unknown) from None
    place = _place_of(ctx.module, wish)
    if not _may_read(ctx, place.wishlist):
        raise CommandRejected(unknown)
    return wish, place


def _moderated(ctx: CommandCtx, wish: Wish) -> Any:
    """The wish's place, for one of its moderators only."""
    place = _place_of(ctx.module, wish)
    if not (_may_read(ctx, place.wishlist) and _moderates(ctx, place.wishlist)):
        raise CommandRejected("only the moderators of its wishlist can do this")
    return place


def _entity_code(title: str, wish_id: str) -> str:
    """What paths and conversations show: the title in short, and enough of the id to be unique."""
    plain = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    words = "-".join(re.findall(r"[a-z0-9]+", plain))
    return f"{words[:40].strip('-') or 'wish'}-{wish_id[:4]}"


def _entity_name(title: str) -> str:
    return title.replace("/", "-")  # an entity's name cannot hold the path's separator


# -- the wishes ----------------------------------------------------------------------------------------


@module.command(
    contract.propose, aggregate=Wish, permission=PERM_WISH, on=lambda _ctx, payload, _id: _object(payload.wishlist)
)
def propose(ctx: CommandCtx, payload: ProposeWish) -> Wish:
    with ctx.module.read_connection() as conn:
        found = conn.execute(
            select(tree.c.type, _archived(tree.c.id).label("archived")).where(tree.c.id == payload.wishlist)
        ).first()
    if found is None or found.type != WISHLIST_TYPE:
        raise CommandRejected("this wishlist does not exist", reason=NO_WISHLIST)
    if found.archived:
        raise CommandRejected("this wishlist is archived: it takes no new wish", reason=NO_WISHLIST)
    return Wish(title=payload.title.strip(), body=payload.body.strip(), author=_member(ctx), wishlist=payload.wishlist)


@module.command(contract.place_wish, aggregate=Wish, permission=PERM_SYSTEM)
def place_wish(ctx: CommandCtx, wish: Wish, payload: Place) -> None:
    wish._place(payload.entity_id, payload.status)


@module.reaction("wishes.Wish.Proposed")
def make_wish_entity(ctx: ReactionCtx, ev: StoredEvent) -> None:
    parent = ev.data["wishlist"]
    scheme = scheme_of(ctx.module, WISH_TYPE, parent)
    status = scheme.codes[0] if scheme is not None else ""
    entity_id = ctx.dispatch_entity(
        entities.create_entity,
        {
            "type": WISH_TYPE,
            "code": _entity_code(ev.data["title"], ev.stream_id),
            "name": _entity_name(ev.data["title"]),
            "parent_id": parent,
            "status": status,
            "attributes": {"wish": ev.stream_id},
        },
    )
    ctx.dispatch("wishes.Wish", "place", Place(entity_id=entity_id, status=status), ev.stream_id)


@module.command(contract.edit, aggregate=Wish, permission=PERM_USE)
def edit(ctx: CommandCtx, wish: Wish, payload: WishText) -> None:
    """Its author until it is accepted (people upvote what they read); moderators at any time."""
    member = _member(ctx)
    place = _place_of(ctx.module, wish)
    if not _moderates(ctx, place.wishlist):
        if wish.author != member:
            raise CommandRejected("only its author and the moderators can edit a wish")
        if not _waits(wish.status, _statuses(ctx.module, place.wishlist, contract.WishRules())):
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


def _waits(status: str, statuses: list[WishStatus]) -> bool:
    """Nobody accepted or declined it: it has none, or the first one."""
    return status == "" or (bool(statuses) and status == statuses[0].code)


@module.command(contract.set_status, aggregate=Wish, permission=PERM_USE)
def set_status(ctx: CommandCtx, wish: Wish, payload: SetStatus) -> None:
    place = _moderated(ctx, wish)
    if wish.merged_into is not None:
        raise CommandRejected("this wish is a duplicate: change the one it was merged into")
    statuses = _statuses(ctx.module, place.wishlist, contract.WishRules())
    status = next((s for s in statuses if s.code == payload.status), None)
    if status is None:
        codes = ", ".join(s.code for s in statuses)
        raise CommandRejected(f"{payload.status!r} is not a status of this wishlist (expected one of: {codes})")
    reason = payload.reason.strip()
    if status.needs_reason and not reason:
        raise CommandRejected(f"say why the wish is {status.label.lower()}: its author and its supporters will read it")
    if (payload.status, reason) != (wish.status, wish.reason):
        wish._ask_status(payload.status, reason, _member(ctx))


@module.reaction("wishes.Wish.StatusAsked")
def give_status(ctx: ReactionCtx, ev: StoredEvent) -> None:
    wish = ctx.load(Wish, ev.stream_id)
    ctx.dispatch_entity(entities.change_status, {"status": ev.data["status"]}, wish.entity_id)


@module.reaction("entities.Entity.StatusChanged")
def follow_entity(ctx: ReactionCtx, ev: StoredEvent) -> None:
    """The entity of a wish has another status, from here or from any other app."""
    flt = EventFilter.of(event_types=["entities.Entity.Created"], stream_ids=[ev.stream_id])
    created = ctx.module.read_events(after=0, limit=1, filter=flt)
    if not created or created[0].data.get("type") != WISH_TYPE:
        return
    wish_id = dict(created[0].data.get("attributes") or {}).get("wish")
    if not isinstance(wish_id, str):
        return  # a wish entity made by hand: nobody proposed it
    try:
        ctx.load(Wish, wish_id)
    except AggregateNotFound:
        return
    ctx.dispatch("wishes.Wish", "follow_status", FollowStatus(status=ev.data["status"], actor=ev.actor), wish_id)


@module.command(contract.follow_status, aggregate=Wish, permission=PERM_SYSTEM)
def follow_status(ctx: CommandCtx, wish: Wish, payload: FollowStatus) -> None:
    status, reason, by = wish.asked
    if status != payload.status:  # changed on the entity itself
        reason, by = "", ctx.module.actor_members([payload.actor]).get(payload.actor, "")
    if (payload.status, reason) != (wish.status, wish.reason):
        wish._set_status(payload.status, reason, by)


@module.command(contract.merge, aggregate=Wish, permission=PERM_USE)
def merge(ctx: CommandCtx, wish: Wish, payload: Merge) -> None:
    place = _moderated(ctx, wish)
    if wish.merged_into is not None:
        raise CommandRejected("this wish was already merged")
    if payload.into == str(wish.id):
        raise CommandRejected("a wish cannot be merged into itself")
    kept, its_place = _load_wish(ctx, payload.into, "the wish to keep does not exist")
    if its_place.wishlist != place.wishlist:
        raise CommandRejected("the wish to keep is in another wishlist: move one of them first")
    if kept.merged_into is not None:
        raise CommandRejected("the wish to keep is itself a duplicate: choose the one it was merged into")
    wish._merge(payload.into, _member(ctx))


# -- votes -----------------------------------------------------------------------------------------------


@module.command(contract.prepare_vote, aggregate=Vote, permission=PERM_USE)
def prepare_vote(ctx: CommandCtx, payload: PrepareVote) -> Vote:
    member = _member(ctx)
    wish, place = _load_wish(ctx, payload.wish_id, "this wish does not exist")
    if wish.merged_into is not None:
        raise CommandRejected("this wish is a duplicate: upvote the one it was merged into", reason=NO_VOTING)
    rules = ctx.module.settings(contract.rules_key, place.wishlist)
    statuses = _statuses(ctx.module, place.wishlist, rules)
    if place.archived:
        raise CommandRejected("this wish is archived: it can no longer be upvoted", reason=NO_VOTING)
    if wish.status not in rules.voting:
        label = next((s.label for s in statuses if s.code == wish.status), wish.status).lower()
        raise CommandRejected(
            "a wish can be upvoted once it is accepted"
            if _waits(wish.status, statuses)
            else f"this wish is {label}: it cannot be upvoted",
            reason=NO_VOTING,
        )
    least = rules.min_vote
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
    Column("wishlist", String(36), nullable=False),  # where it was proposed
    Column("status", String(50), nullable=False, index=True),
    Column("reason", Text, nullable=False),
    Column("merged_into", String(36), nullable=True),
    Column("entity_id", String(36), nullable=True, index=True),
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
                        wishlist=d["wishlist"],
                        status="",
                        reason="",
                        created_at=ev.occurred_at,
                        changed_at=ev.occurred_at,
                    )
                )
            case "Wish.Placed":
                conn.execute(update(wishes).where(this).values(entity_id=d["entity_id"], status=d["status"]))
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


def _home() -> Any:
    """The wishlist a wish is in now (its entity may have been moved)."""
    return func.coalesce(tree.c.parent_id, wishes.c.wishlist)


def _with_place(*cols: Any) -> Any:
    return select(*cols).select_from(wishes.outerjoin(tree, tree.c.id == wishes.c.entity_id))


def _wishlists(ctx: QueryCtx, *, moderated: bool = False) -> list[Wishlist]:
    """The wishlists the caller may read (or only those they also moderate), by title."""
    t = tree
    rows = ctx.conn.execute(
        select(t.c.id, t.c.name)
        .where(t.c.type == WISHLIST_TYPE, ~_archived(t.c.id), ctx.visible(t.c.id, "entities:read"))
        .order_by(func.lower(t.c.name), t.c.id)
    ).all()
    found = []
    for r in rows:
        moderator = _moderates(ctx, r.id)
        if moderated and not moderator:
            continue
        rules = ctx.module.settings(contract.rules_key, r.id, conn=ctx.conn)
        found.append(
            Wishlist(
                id=r.id,
                title=r.name,
                can_wish=ctx.member_id is not None and ctx.module.allows(ctx.principal, PERM_WISH, _object(r.id)),
                moderator=moderator,
                min_vote=rules.min_vote,
                statuses=_statuses(ctx.module, r.id, rules, ctx.conn),
            )
        )
    if found:
        waiting = _with_place(_home().label("home"), func.count().label("n")).where(_shown(found, "waiting"))
        counts = {r.home: r.n for r in ctx.conn.execute(waiting.group_by(_home()))}
        found = [w.model_copy(update={"waiting": counts.get(w.id, 0)}) for w in found]
    return found


def _shown(lists: Iterable[Wishlist], show: str) -> Any:
    """The wishes of these lists, without the duplicates that were merged and the archived ones."""
    conditions = []
    for w in lists:
        of_list = _home() == w.id
        if show == "open":
            of_list = and_(of_list, wishes.c.status.not_in([s.code for s in w.statuses if s.over]))
        elif show == "waiting":
            of_list = and_(of_list, wishes.c.status.in_(["", *(s.code for s in w.statuses[:1])]))
        conditions.append(of_list)
    return and_(
        or_(false(), *conditions), wishes.c.merged_into.is_(None), func.coalesce(tree.c.archived, false()).is_(false())
    )


@module.query(contract.wishlists, permission=PERM_READ, projections=READS)
def wishlists(ctx: QueryCtx, params: NoParams) -> Wishlists:
    t, may = tree, partial(ctx.module.allows, ctx.principal)
    rows = ctx.conn.execute(
        select(t.c.id, t.c.name)
        .where(t.c.type == GROUP_TYPE, t.c.archived.is_(False))
        .order_by(func.lower(t.c.name), t.c.id)
    ).all()
    groups = [
        WishlistGroup(id=r.id, title=r.name, can_share=may("access:admin", _object(r.id)))
        for r in rows
        if may("entities:write", _object(r.id))
    ]
    first = not rows and may("entities:write")  # with its group
    return Wishlists(lists=_wishlists(ctx), groups=groups, can_create=bool(groups) or first)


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


def _rows(ctx: QueryCtx, lists: Iterable[Wishlist], *where: Any, sort: str = "top", limit: int = 500) -> list[WishRow]:
    """The wishes ``where``, among those of ``lists``."""
    me, by_id = ctx.member_id, {w.id: w for w in lists}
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
        select(
            wishes,
            _home().label("home"),
            func.coalesce(tree.c.archived, false()).label("archived"),
            trust.label("trust"),
            func.coalesce(counted.c.people, 0).label("people"),
        )
        .select_from(
            wishes.outerjoin(tree, tree.c.id == wishes.c.entity_id).outerjoin(counted, counted.c.wish_id == wishes.c.id)
        )
        .where(_home().in_(list(by_id)), *where)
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

    def row(r: Any) -> WishRow:
        of_list = by_id[r.home]
        status, waiting = of_list.status(r.status), _waits(r.status, of_list.statuses)
        return WishRow(
            id=r.id,
            title=r.title,
            body=r.body,
            author=r.author,
            author_name=names.get(r.author, ""),
            mine=r.author == me,
            wishlist=of_list.id,
            wishlist_title=of_list.title,
            status=r.status,
            status_label=status.label if status is not None else r.status,
            status_color=status.color if status is not None else "grey",
            reason=r.reason,
            trust=r.trust,
            people=r.people,
            supporters=[names[m] for m in supporters.get(r.id, []) if m in names],
            my_trust=mine.get(r.id, 0),
            can_vote=status is not None and status.votes and r.merged_into is None and not r.archived,
            waiting=waiting,
            can_edit=of_list.moderator or (r.author == me and waiting),
            merged_into=r.merged_into,
            entity_id=r.entity_id,
            created_at=_utc(r.created_at),
            changed_at=_utc(r.changed_at),
        )

    return [row(r) for r in rows]


@module.query(contract.list_wishes, permission=PERM_READ, projections=READS)
def list_wishes(ctx: QueryCtx, params: ListParams) -> list[WishRow]:
    """The wishes, without the duplicates that were merged and the archived ones."""
    lists = [w for w in _wishlists(ctx, moderated=params.moderated) if not params.wishlist or w.id == params.wishlist]
    where: list[Any] = [_shown(lists, params.show)]
    if params.statuses:
        where.append(wishes.c.status.in_(params.statuses))
    if params.mine:
        where.append(wishes.c.author == (ctx.member_id or ""))
    where += [wishes.c.search.contains(w, autoescape=True) for w in params.search.casefold().split()]
    return _rows(ctx, lists, *where, sort=params.sort, limit=params.limit)


@module.query(contract.get_wish, permission=PERM_READ, projections=READS)
def get_wish(ctx: QueryCtx, params: WishParams) -> WishRow:
    found = _rows(ctx, _wishlists(ctx), wishes.c.id == params.id)
    if not found:
        raise AggregateNotFound(params.id)
    return found[0]


@module.query(contract.votes, permission=PERM_READ, projections=READS)
def list_votes(ctx: QueryCtx, params: VotesParams) -> VotesPage:
    """Who spent trust on a wish, the latest first (its merged duplicates' votes too)."""
    home = ctx.conn.execute(_with_place(_home()).where(wishes.c.id == params.wish_id)).scalar_one_or_none()
    if home is None or not _may_read(ctx, home):
        raise AggregateNotFound(params.wish_id)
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
    n = sum(w.waiting for w in _wishlists(ctx, moderated=True))
    text = f"{n} new {'wish' if n == 1 else 'wishes'} to accept or decline" if n else ""
    return Attention(count=n, text=text, page="/moderation")


module.attention = attention

__all__ = ["STATUSES", "module"]
