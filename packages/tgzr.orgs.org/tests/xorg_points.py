"""A stand-in for the TGZR Points service org's module (cross-org.md, goal 2).

Not the product: just enough to prove the core provides what it needs. Its namespace is not
``points``, the real module's (V3-D89): event classes are found by their type, one per process.

- ``goalpoints.Issuer`` (stream: uuid5 of the issuing org's actor): ``QuotaSet`` by
  the service org's admin, ``Granted`` by the issuer (a linked org acting as an
  org) within its quota.
- ``goalpoints.Wallet`` (stream: uuid5 of the member): ``Spent`` (may go negative).
- ``goalpoints.balance``: a member's balance (grants minus spends).

``goalpoints:issue`` is granted by ``contributor`` on the pool entity, which the
service org gives linked orgs' link principals (a studio acting as an org).
``goalpoints:spend`` is a member's (V3-D38): a person spends their own points with
their own token (open membership), never another person's.
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel
from sqlalchemy import Column, Integer, MetaData, String, Table, func, select
from tgzr.orgs.org.modules import CommandCtx, CommandRejected, Module, OrgAggregate, Projection, QueryCtx, event

_NS = uuid.UUID("9f1c2d3e-4b5a-6978-8a9b-0c1d2e3f4a5b")

module = Module(
    namespace="goalpoints",
    version="0.1.0",
    publisher="tests",
    description="Points stand-in (tests)",
    permissions={
        "goalpoints:issue": {"entity": "contributor"},
        "goalpoints:spend": {"org": "member"},
        "goalpoints:admin": {"org": "admin"},
        "goalpoints:read": {"org": "member"},
    },
)


def issuer_stream(actor: str) -> str:
    return str(uuid.uuid5(_NS, "issuer:" + actor))


def wallet_stream(member: str) -> str:
    return str(uuid.uuid5(_NS, "wallet:" + member))


class Issuer(OrgAggregate):
    TOPIC = "goalpoints.Issuer"
    quota: int = 0
    granted: int = 0

    class QuotaSet(OrgAggregate.Event):
        TOPIC = "goalpoints.Issuer.QuotaSet"
        actor: str
        quota: int

    class Granted(OrgAggregate.Event):
        TOPIC = "goalpoints.Issuer.Granted"
        member: str
        amount: int

    @event(QuotaSet)
    def _quota(self, actor: str, quota: int) -> None:
        self.quota = quota

    @event(Granted)
    def _granted(self, member: str, amount: int) -> None:
        self.granted += amount


class Wallet(OrgAggregate):
    TOPIC = "goalpoints.Wallet"

    class Spent(OrgAggregate.Event):
        TOPIC = "goalpoints.Wallet.Spent"
        member: str
        amount: int
        charged_by: str

    @event(Spent)
    def _spent(self, member: str, amount: int, charged_by: str) -> None:
        pass


module.aggregate(Issuer, read_permission="goalpoints:admin")
module.aggregate(Wallet, read_permission="goalpoints:admin")


class SetQuota(BaseModel):
    actor: str
    quota: int


class Grant(BaseModel):
    pool: str
    member: str
    amount: int


class Spend(BaseModel):
    pool: str
    member: str
    amount: int


def _pool(ctx, payload, aggregate_id) -> str:
    return f"entity:{payload.pool}"


def _load(ctx: CommandCtx, cls, sid: str):
    from tgzr.orgs.eventstore import AggregateNotFound

    try:
        return ctx.load(cls, sid)
    except AggregateNotFound:
        return cls.blank(sid)


@module.command(Issuer, "set_quota", permission="goalpoints:admin", creates=True)
def set_quota(ctx: CommandCtx, payload: SetQuota) -> Issuer:
    issuer = _load(ctx, Issuer, issuer_stream(payload.actor))
    issuer._quota(actor=payload.actor, quota=payload.quota)
    return issuer


@module.command(Issuer, "grant", permission="goalpoints:issue", creates=True, on=_pool)
def grant(ctx: CommandCtx, payload: Grant) -> Issuer:
    """The issuer is the caller (a linked org's principal): its quota applies."""
    issuer = _load(ctx, Issuer, issuer_stream(ctx.principal.actor))
    if issuer.granted + payload.amount > issuer.quota:
        raise CommandRejected(f"quota exceeded: {issuer.granted} of {issuer.quota} already granted")
    issuer._granted(member=payload.member, amount=payload.amount)
    return issuer


@module.command(Wallet, "spend", permission="goalpoints:spend", creates=True)
def spend(ctx: CommandCtx, payload: Spend) -> Wallet:
    """A person spends their own points (their own identity, V3-D38)."""
    if payload.member != ctx.principal.actor:
        raise CommandRejected("a person spends their own points only")
    wallet = _load(ctx, Wallet, wallet_stream(payload.member))
    wallet._spent(member=payload.member, amount=payload.amount, charged_by=ctx.principal.actor)
    return wallet


md = MetaData()
moves = Table(
    "goalpoints_moves",
    md,
    Column("position", Integer, primary_key=True),
    Column("member", String(600), nullable=False),
    Column("amount", Integer, nullable=False),
)


class Moves(Projection):
    name = "goalpoints.moves"
    metadata = md
    event_types = frozenset({Issuer.Granted.TOPIC, Wallet.Spent.TOPIC})

    def handle(self, conn, ev) -> None:
        sign = 1 if ev.event_type == Issuer.Granted.TOPIC else -1
        conn.execute(
            moves.insert().values(position=ev.position, member=ev.data["member"], amount=sign * ev.data["amount"])
        )


module.projection(Moves())


class BalanceParams(BaseModel):
    member: str


class Balance(BaseModel):
    member: str
    balance: int


@module.query("balance", permission="goalpoints:read", projections=("goalpoints.moves",))
def balance(ctx: QueryCtx, params: BalanceParams) -> Balance:
    total = ctx.conn.execute(select(func.coalesce(func.sum(moves.c.amount), 0)).where(moves.c.member == params.member))
    return Balance(member=params.member, balance=int(total.scalar_one()))
