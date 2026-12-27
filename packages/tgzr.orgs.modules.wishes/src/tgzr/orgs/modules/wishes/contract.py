"""wishes: contract (module API 3.1, V3-D89). Importable without the org.

Members propose wishes; moderators accept them, follow them up and merge duplicates. An accepted
wish is upvoted by spending trust, in three steps so nobody pays for nothing::

    vote = session.command(wishes.prepare_vote, {"wish_id": wish, "amount": 10}).aggregate_id
    # the person confirms, and pays 10 trust for the reference `vote` at the points org
    session.command(wishes.confirm_vote, {"receipt": token}, aggregate_id=vote)

A vote that was paid can always be confirmed later (``pending_votes``).
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field
from tgzr.orgs.contract import CommandRef, DomainEvent, NoParams, NoPayload, OrgRelationRef, QueryRef, SettingsKeyRef

NAMESPACE = "wishes"
APP = "wishes"  # what a receipt for a vote names
VOTE_KIND = "trust"

WISHLIST_TYPE, WISH_TYPE = "wishlist", "wish"  # entity types: a wish's entity holds its conversation

Status = Literal["proposed", "accepted", "planned", "in_progress", "done", "declined"]
STATUSES: dict[str, str] = {
    "proposed": "Proposed",
    "accepted": "Accepted",
    "planned": "Planned",
    "in_progress": "In progress",
    "done": "Done",
    "declined": "Declined",
}
VOTING: tuple[str, ...] = ("accepted", "planned", "in_progress")  # the statuses in which a wish can be upvoted
OVER: tuple[str, ...] = ("done", "declined")

MAX_TITLE, MAX_BODY = 150, 10_000

MODERATOR = OrgRelationRef(
    NAMESPACE,
    "moderator",
    title="Wishes moderators",
    description="Accept, decline and follow up wishes, edit them, and merge duplicates.",
)

# Reasons of refusals (CommandRejected(reason=...)).
NOT_OPEN = "no_wishlist"
NO_VOTING = "voting_closed"


class WishRules(BaseModel):
    min_vote: int = Field(default=10, ge=1, le=1_000_000, description="The least trust a vote can spend")


rules_key = SettingsKeyRef[WishRules]("wishes.rules")

# -- events ---------------------------------------------------------------------------------


class WishlistOpened(DomainEvent):
    TOPIC = "wishes.Wishlist.Opened"
    title: str


class WishlistPlaced(DomainEvent):
    TOPIC = "wishes.Wishlist.Placed"
    entity_id: str


class WishProposed(DomainEvent):
    TOPIC = "wishes.Wish.Proposed"
    title: str
    body: str
    author: str  # member id


class WishPlaced(DomainEvent):
    """The wish has its entity: it can be discussed."""

    TOPIC = "wishes.Wish.Placed"
    entity_id: str


class WishEdited(DomainEvent):
    TOPIC = "wishes.Wish.Edited"
    title: str
    body: str
    by: str


class WishStatusChanged(DomainEvent):
    TOPIC = "wishes.Wish.StatusChanged"
    status: str
    reason: str = ""
    by: str


class WishMerged(DomainEvent):
    """A duplicate: its votes count for ``into`` from now on."""

    TOPIC = "wishes.Wish.Merged"
    into: str
    by: str


class VotePrepared(DomainEvent):
    TOPIC = "wishes.Vote.Prepared"
    wish_id: str
    member: str
    amount: int


class VoteConfirmed(DomainEvent):
    TOPIC = "wishes.Vote.Confirmed"
    wish_id: str
    member: str
    amount: int


class VoteCancelled(DomainEvent):
    TOPIC = "wishes.Vote.Cancelled"


# -- commands -------------------------------------------------------------------------------


class OpenWishlist(BaseModel):
    title: str = Field(default="Wishes", min_length=1, max_length=100)


class WishText(BaseModel):
    title: str = Field(min_length=3, max_length=MAX_TITLE)
    body: str = Field(default="", max_length=MAX_BODY, description="Markdown")


class SetStatus(BaseModel):
    status: Status
    reason: str = Field(default="", max_length=1000, description="Needed to decline a wish")


class Merge(BaseModel):
    into: str = Field(description="The id of the wish that is kept")


class Place(BaseModel):
    """The module's own: the entity made for a wish or the wishlist."""

    entity_id: str


class PrepareVote(BaseModel):
    wish_id: str
    amount: int = Field(ge=1, le=1_000_000)


class ConfirmVote(BaseModel):
    receipt: str = Field(max_length=10_000)


open_wishlist = CommandRef[OpenWishlist]("wishes.Wishlist.open", creates=True)
place_wishlist = CommandRef[Place]("wishes.Wishlist.place")
propose = CommandRef[WishText]("wishes.Wish.propose", creates=True)
place_wish = CommandRef[Place]("wishes.Wish.place")
edit = CommandRef[WishText]("wishes.Wish.edit")
set_status = CommandRef[SetStatus]("wishes.Wish.set_status")
merge = CommandRef[Merge]("wishes.Wish.merge")
prepare_vote = CommandRef[PrepareVote]("wishes.Vote.prepare", creates=True)
confirm_vote = CommandRef[ConfirmVote]("wishes.Vote.confirm")
cancel_vote = CommandRef[NoPayload]("wishes.Vote.cancel")

# -- queries --------------------------------------------------------------------------------


class Board(BaseModel):
    """The wishlist, for the caller."""

    open: bool
    title: str = ""
    entity_id: str | None = None
    can_open: bool = False
    moderator: bool = False
    min_vote: int
    proposed: int = Field(default=0, description="Wishes waiting to be accepted")


class WishRow(BaseModel):
    id: str
    title: str
    body: str
    author: str
    author_name: str
    mine: bool
    status: str
    reason: str = ""
    trust: int = Field(description="Spent on it by everyone: its rank")
    people: int = Field(description="How many people spent some")
    supporters: list[str] = Field(
        default_factory=list[str], description="The names of those who spent some last, the latest first (10 at most)"
    )
    my_trust: int = 0
    can_vote: bool = False
    can_edit: bool = False
    merged_into: str | None = None
    entity_id: str | None = None
    created_at: datetime
    changed_at: datetime


class ListParams(BaseModel):
    statuses: list[Status] = Field(default_factory=list[Status], description="Empty: all of them")
    search: str = Field(default="", max_length=200, description="Every word must be in the title or the text")
    mine: bool = False
    sort: Literal["top", "new"] = "top"
    limit: int = Field(default=200, ge=1, le=500)


class WishParams(BaseModel):
    id: str


class PendingVote(BaseModel):
    id: str
    wish_id: str
    title: str
    amount: int


class VotesParams(BaseModel):
    wish_id: str
    limit: int = Field(default=20, ge=1, le=200)
    skip: int = Field(default=0, ge=0)


class VoteRow(BaseModel):
    id: str
    member: str
    name: str
    amount: int
    at: datetime


class VotesPage(BaseModel):
    votes: list[VoteRow] = Field(description="The latest first")
    more: bool = False


class VotedParams(BaseModel):
    votes: list[str] = Field(max_length=200, description="Vote ids: the references of payments")


class Voted(BaseModel):
    wish_id: str
    title: str


board = QueryRef[NoParams, Board]("wishes.board")
list_wishes = QueryRef[ListParams, list[WishRow]]("wishes.list")
get_wish = QueryRef[WishParams, WishRow]("wishes.get")
votes = QueryRef[VotesParams, VotesPage]("wishes.votes")
voted = QueryRef[VotedParams, dict[str, Voted]]("wishes.voted")
pending_votes = QueryRef[NoParams, list[PendingVote]]("wishes.pending_votes")
