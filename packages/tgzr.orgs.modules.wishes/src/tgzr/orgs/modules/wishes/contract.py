"""wishes: contract (module API 3.1, V3-D89). Importable without the org.

A wishlist is an entity of type ``wishlist``, and a wish is an entity under it. There may be several
lists, each with its own access, settings (:data:`rules_key`) and statuses (the ``status`` module's
scheme of the type ``wish``, :data:`SCHEME` unless one is chosen). They are in a group, an entity of
type ``wishlists`` at the top of the org's tree: what is granted or set on it goes for all its lists.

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

# Entity types, each under the one before. A wish's entity holds its conversation.
GROUP_TYPE, WISHLIST_TYPE, WISH_TYPE = "wishlists", "wishlist", "wish"

SCHEME = "wishes"  # the status scheme this module brings: proposed, accepted, planned...

MAX_TITLE, MAX_BODY = 150, 10_000

MODERATOR = OrgRelationRef(
    NAMESPACE,
    "moderator",
    title="Wishes moderators",
    description="Accept, decline and follow up wishes, edit them, and merge duplicates, in every wishlist "
    "(the editors of a wishlist moderate that one).",
)

# Reasons of refusals (CommandRejected(reason=...)).
NO_WISHLIST = "no_wishlist"
NO_VOTING = "voting_closed"


class WishRules(BaseModel):
    """Set on a wishlist, or on their group for all its lists."""

    min_vote: int = Field(default=10, ge=1, le=1_000_000, description="The least trust an upvote can spend")
    voting: list[str] = Field(
        default_factory=lambda: ["accepted", "planned", "in_progress"],
        description="The statuses (their codes) in which a wish can be upvoted",
    )


rules_key = SettingsKeyRef[WishRules]("wishes.rules")

# -- events ---------------------------------------------------------------------------------


class WishProposed(DomainEvent):
    TOPIC = "wishes.Wish.Proposed"
    title: str
    body: str
    author: str  # member id
    wishlist: str  # the entity it was proposed in


class WishPlaced(DomainEvent):
    """The wish has its entity: it can be discussed."""

    TOPIC = "wishes.Wish.Placed"
    entity_id: str
    status: str


class WishEdited(DomainEvent):
    TOPIC = "wishes.Wish.Edited"
    title: str
    body: str
    by: str


class WishStatusAsked(DomainEvent):
    """A moderator gives the wish a status: its entity gets it next."""

    TOPIC = "wishes.Wish.StatusAsked"
    status: str
    reason: str = ""
    by: str


class WishStatusChanged(DomainEvent):
    """The wish's entity has another status: asked here, or changed on the entity itself."""

    TOPIC = "wishes.Wish.StatusChanged"
    status: str
    reason: str = ""
    by: str = ""  # member id; empty: not a member (a service)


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


class WishText(BaseModel):
    title: str = Field(min_length=3, max_length=MAX_TITLE)
    body: str = Field(default="", max_length=MAX_BODY, description="Markdown")


class ProposeWish(WishText):
    wishlist: str = Field(description="The wishlist's entity id")


class SetStatus(BaseModel):
    status: str = Field(max_length=50, description="A status of the wishlist's scheme")
    reason: str = Field(default="", max_length=1000, description="Needed for a wish that will not be done")


class Merge(BaseModel):
    into: str = Field(description="The id of the wish that is kept")


class Place(BaseModel):
    """The module's own: the entity made for a wish."""

    entity_id: str
    status: str


class FollowStatus(BaseModel):
    """The module's own: the status the wish's entity has now."""

    status: str
    actor: str = Field(description="Whose event it was")


class PrepareVote(BaseModel):
    wish_id: str
    amount: int = Field(ge=1, le=1_000_000)


class ConfirmVote(BaseModel):
    receipt: str = Field(max_length=10_000)


propose = CommandRef[ProposeWish]("wishes.Wish.propose", creates=True)
place_wish = CommandRef[Place]("wishes.Wish.place")
edit = CommandRef[WishText]("wishes.Wish.edit")
set_status = CommandRef[SetStatus]("wishes.Wish.set_status")
follow_status = CommandRef[FollowStatus]("wishes.Wish.follow_status")
merge = CommandRef[Merge]("wishes.Wish.merge")
prepare_vote = CommandRef[PrepareVote]("wishes.Vote.prepare", creates=True)
confirm_vote = CommandRef[ConfirmVote]("wishes.Vote.confirm")
cancel_vote = CommandRef[NoPayload]("wishes.Vote.cancel")

# -- queries --------------------------------------------------------------------------------


class WishStatus(BaseModel):
    """A status of a wishlist's scheme. The first one is a new wish's."""

    code: str
    label: str
    color: str = Field(description="A Quasar color name or #rrggbb")
    over: bool = Field(description="Nothing more will happen: done, or not to be done")
    needs_reason: bool = Field(description="It will not be done: say why")
    votes: bool = Field(description="The wish can be upvoted")


class Wishlist(BaseModel):
    """A wishlist, for the caller."""

    id: str = Field(description="Its entity")
    title: str
    can_wish: bool = Field(description="The caller may propose in it (contributor)")
    moderator: bool = False
    min_vote: int
    statuses: list[WishStatus]
    waiting: int = Field(default=0, description="Wishes nobody accepted or declined yet: in the first status")

    def status(self, code: str) -> WishStatus | None:
        return next((s for s in self.statuses if s.code == code), None)


class WishlistGroup(BaseModel):
    """An entity wishlists are created in."""

    id: str
    title: str
    can_share: bool = Field(description="The caller may give others access to its lists (manager)")


class Wishlists(BaseModel):
    lists: list[Wishlist] = Field(description="Those the caller may read, by title")
    groups: list[WishlistGroup] = Field(
        default_factory=list["WishlistGroup"], description="Those the caller may create a wishlist in, by title"
    )
    can_create: bool = Field(
        default=False, description="The caller may create a wishlist: in one of ``groups``, or the org's first group"
    )


class WishRow(BaseModel):
    id: str
    title: str
    body: str
    author: str
    author_name: str
    mine: bool
    wishlist: str = Field(description="The entity of the list it is in")
    wishlist_title: str
    status: str
    status_label: str
    status_color: str
    reason: str = ""
    trust: int = Field(description="Spent on it by everyone: its rank")
    people: int = Field(description="How many people spent some")
    supporters: list[str] = Field(
        default_factory=list[str], description="The names of those who spent some last, the latest first (10 at most)"
    )
    my_trust: int = 0
    can_vote: bool = False
    waiting: bool = Field(default=False, description="Nobody accepted or declined it yet")
    can_edit: bool = False
    merged_into: str | None = None
    entity_id: str | None = None
    created_at: datetime
    changed_at: datetime


class ListParams(BaseModel):
    wishlist: str = Field(default="", description="A wishlist's entity id; empty: all that the caller may read")
    moderated: bool = Field(default=False, description="Only in the wishlists the caller moderates")
    show: Literal["all", "open", "waiting"] = Field(
        default="all", description="open: not over; waiting: not accepted or declined yet"
    )
    statuses: list[str] = Field(default_factory=list[str], description="Their codes; empty: any")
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


wishlists = QueryRef[NoParams, Wishlists]("wishes.wishlists")
list_wishes = QueryRef[ListParams, list[WishRow]]("wishes.list")
get_wish = QueryRef[WishParams, WishRow]("wishes.get")
votes = QueryRef[VotesParams, VotesPage]("wishes.votes")
voted = QueryRef[VotedParams, dict[str, Voted]]("wishes.voted")
pending_votes = QueryRef[NoParams, list[PendingVote]]("wishes.pending_votes")
