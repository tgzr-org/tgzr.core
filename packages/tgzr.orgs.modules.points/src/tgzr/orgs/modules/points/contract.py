"""points: contract (module API 3.1, V3-D89). Importable without the org.

One wallet per person, named by who they are in every org: their ``<issuer>|<subject>``, the
actor of their events. The kinds of points (boosts, trust...) and how they are earned come from
other modules (``tgzr.orgs.modules.boosts``).

A person gives and spends their own points, never someone else's. Spending answers with a
**receipt**: a token this org signs for the org that is paid, which that org's module checks
(``tgzr.orgs.modules.points_client``)::

    session.command(points.spend, {"kind": "trust", "amount": 10, "org": shop_url, "app": "wishes",
                                   "reference": vote_id})
    token = session.query(points.receipt, {"org": shop_url, "reference": vote_id})
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field
from tgzr.orgs.contract import CommandRef, DomainEvent, NoParams, OrgRelationRef, QueryRef

NAMESPACE = "points"

KIND_PATTERN = r"^[a-z][a-z0-9_]*$"
ACTOR_PATTERN = r"^[^|]+\|.+$"
MAX_AMOUNT = 1_000_000

ISSUER = OrgRelationRef(
    NAMESPACE,
    "issuer",
    title="Points issuers",
    description="Grant points to anyone: people, services, or linked orgs.",
)

# Reasons of refusals (CommandRejected(reason=...)).
NOT_ENOUGH = "not_enough_points"
TOO_EARLY = "nothing_to_earn"

# -- events ---------------------------------------------------------------------------------


class WalletGranted(DomainEvent):
    """Points added to a wallet: earned under a rule (``rule``, with what it remembers in
    ``state``), or given by an issuer (``reason``)."""

    TOPIC = "points.Wallet.Granted"
    owner: str
    kind: str
    amount: int
    rule: str = ""
    state: dict[str, int | str] = Field(default_factory=dict)
    reason: str = ""


class WalletGave(DomainEvent):
    TOPIC = "points.Wallet.Gave"
    owner: str
    kind: str
    amount: int
    to: str


class WalletReceived(DomainEvent):
    """A gift arrived: ``amount`` of ``kind`` turned into ``got`` of ``got_kind``; what is too
    little to give one more (``rest``, of ``kind``) waits for the next gift."""

    TOPIC = "points.Wallet.Received"
    owner: str
    sender: str
    kind: str
    amount: int
    got_kind: str
    got: int
    rest: int


class WalletSpent(DomainEvent):
    TOPIC = "points.Wallet.Spent"
    owner: str
    kind: str
    amount: int
    org: str  # the URL of the org that is paid
    app: str
    reference: str  # what it is for, opaque here


# -- commands -------------------------------------------------------------------------------


class Claim(BaseModel):
    rule: str = Field(max_length=100, description="An earning rule's name, such as boosts.daily")


class Give(BaseModel):
    kind: str = Field(pattern=KIND_PATTERN)
    amount: int = Field(ge=1, le=MAX_AMOUNT)
    to: str = Field(pattern=ACTOR_PATTERN, max_length=500, description="Who gets it: <issuer>|<subject>")


class Spend(BaseModel):
    kind: str = Field(pattern=KIND_PATTERN)
    amount: int = Field(ge=1, le=MAX_AMOUNT)
    org: str = Field(min_length=1, max_length=500, description="The URL of the org that is paid")
    app: str = Field(min_length=1, max_length=100, examples=["wishes"])
    reference: str = Field(min_length=1, max_length=200, description="What it is for, in that org: paid once")


class Grant(BaseModel):
    kind: str = Field(pattern=KIND_PATTERN)
    amount: int = Field(ge=1, le=MAX_AMOUNT)
    to: str = Field(pattern=ACTOR_PATTERN, max_length=500)
    reason: str = Field(default="", max_length=200)


class Receive(BaseModel):
    """The module's own: a gift reaching its wallet."""

    owner: str
    sender: str
    kind: str
    amount: int


claim = CommandRef[Claim]("points.Wallet.claim", creates=True)
give = CommandRef[Give]("points.Wallet.give", creates=True)
spend = CommandRef[Spend]("points.Wallet.spend", creates=True)
grant = CommandRef[Grant]("points.Wallet.grant", creates=True)
receive = CommandRef[Receive]("points.Wallet.receive", creates=True)

# -- queries --------------------------------------------------------------------------------


class KindInfo(BaseModel):
    name: str
    title: str
    icon: str = ""
    description: str = ""
    gives: str | None = Field(default=None, description="The kind a person gets from this one, given to them")
    per: int = Field(default=1, description="How many of this one give one of those")
    verb: str = Field(default="", description="Using them, as people say it: Boost, Trust")
    past: str = Field(default="", description="The same, done: Boosted, Trusted")
    public: bool = Field(default=False, description="Anyone may read how many a person has")


class RuleInfo(BaseModel):
    """An earning rule, for the caller."""

    name: str
    title: str
    description: str = ""
    available: int = Field(description="What claiming it now would give; 0: nothing for now")
    kind: str
    state: dict[str, int | str] = Field(default_factory=dict)
    base: int = Field(default=0, description="What it gives, before what multiplies it; 0: not said")
    times: int = Field(default=1, description="What multiplies ``base`` for the caller")
    most_times: int = Field(default=0, description="The most ``times`` can be; 0: not said")
    times_title: str = Field(default="", description="What ``times`` is, for people")
    times_help: str = Field(default="", description="How ``times`` grows, for people")


class Balance(BaseModel):
    kind: str
    amount: int
    earned: int = Field(description="Everything that ever came in, spent or not")
    rest: int = Field(default=0, description="Received, and too little yet to give one of the kind it gives")


class WalletInfo(BaseModel):
    owner: str
    balances: dict[str, Balance]
    rules: list[RuleInfo]


class Move(BaseModel):
    at: datetime
    kind: str
    amount: int = Field(description="Positive: came in")
    what: str  # earned, granted, gave, received, spent
    other: str = Field(default="", description="The person given to or received from: <issuer>|<subject>")
    other_name: str = Field(default="", description="Their name in this org, if they are a member")
    given: int = Field(default=0, description="received: how many were given, of the kind that turned into this one")
    org: str = ""
    app: str = ""
    reference: str = Field(default="", description="spent: what it was for, as ``app`` in ``org`` names it")
    rule: str = ""
    reason: str = ""


class HistoryParams(BaseModel):
    limit: int = Field(default=50, ge=1, le=200)
    before: int | None = Field(default=None, description="Older than this position (HistoryPage.next)")
    since: datetime | None = Field(default=None, description="From then on (a week, a month...)")
    until: datetime | None = Field(default=None, description="Before then")


class HistoryPage(BaseModel):
    moves: list[Move]
    next: int | None = Field(default=None, description="More in the asked period: ask again with ``before``")
    older: datetime | None = Field(default=None, description="The last move before ``since``, if any")


class ReceiptParams(BaseModel):
    org: str
    reference: str


class ReceiptAnswer(BaseModel):
    token: str | None = Field(description="None: nothing was paid for this")


class ScoresParams(BaseModel):
    people: list[str] = Field(max_length=200, description="<issuer>|<subject> each")


class Receipt(BaseModel):
    """What a receipt's token says, once checked."""

    owner: str
    kind: str
    amount: int
    app: str
    reference: str


kinds = QueryRef[NoParams, list[KindInfo]]("points.kinds")
wallet = QueryRef[NoParams, WalletInfo]("points.wallet")
history = QueryRef[HistoryParams, HistoryPage]("points.history")
receipt = QueryRef[ReceiptParams, ReceiptAnswer]("points.receipt")
scores = QueryRef[ScoresParams, dict[str, dict[str, Balance]]]("points.scores")
