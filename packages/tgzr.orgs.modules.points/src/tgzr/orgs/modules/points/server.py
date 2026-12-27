"""points, org side (needs ``tgzr.orgs.modules.points[org]``), V3-D89, wishes.md.

* ``points.Wallet``: one per person (its id comes from their ``<issuer>|<subject>``), so its
  balance is checked and changed in one step: two spends at once never both pass.
* **Kinds and rules come from other modules** (the extension points ``points.kinds`` and
  ``points.rules``): this module holds points without knowing what they are for.
* **A gift** leaves the giver's wallet in the command; a reaction (exactly once per gift) brings
  it to the receiver's, turned into the kind it gives.
* **Spending** is paid once per (org, reference): asked again, nothing more is taken. The receipt
  is signed on demand from the wallet, so it can always be asked for again.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import BigInteger, Column, DateTime, Integer, MetaData, String, Table, func, insert, select
from tgzr.orgs.contract import NoParams
from tgzr.orgs.eventstore import AggregateNotFound
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    EdgeInfo,
    Module,
    ModuleContext,
    OrgAggregate,
    Projection,
    QueryCtx,
    ReactionCtx,
    StoredEvent,
    event,
)

from . import contract
from ._version import __version__
from .contract import (
    NOT_ENOUGH,
    TOO_EARLY,
    Balance,
    Claim,
    Give,
    Grant,
    HistoryPage,
    HistoryParams,
    KindInfo,
    Move,
    Receipt,
    ReceiptAnswer,
    ReceiptParams,
    Receive,
    RuleInfo,
    ScoresParams,
    Spend,
    WalletInfo,
)

NICE_CLIENT = "tgzr.edge.nice_client"
APP = "tgzr.edge.nice_apps.points"
PERM_USE = "points:use"
PERM_GRANT = "points:grant"
PERM_ADMIN = "points:admin"
PERM_SYSTEM = "points:system"  # the module's own reaction
_NS = uuid.UUID("5d0b7c52-0f0c-4b43-9a53-0e1c1f6f2a89")


# -- what other modules contribute -------------------------------------------------------------


@dataclass(frozen=True)
class PointKind:
    """A kind of points, contributed to ``points.kinds``. ``gives``: the kind a person gets when
    this one is given to them, ``per(ctx)`` of it for one (None: it cannot be given). ``public``:
    anyone may read how many a person has. ``verb`` and ``past``: using them, as people say it."""

    name: str
    title: str
    icon: str = ""
    description: str = ""
    gives: str | None = None
    per: Callable[[ModuleContext], int] = lambda ctx: 1
    public: bool = False
    verb: str = ""
    past: str = ""


@dataclass(frozen=True)
class Bonus:
    """What a rule gives now, taken apart for people: ``base``, times ``times`` (``title``), which
    can grow up to ``most``, as ``help`` explains."""

    base: int
    times: int
    title: str
    most: int = 0
    help: str = ""


@dataclass(frozen=True)
class Earned:
    amount: int
    state: dict[str, int | str] = field(default_factory=dict)  # what the rule needs to know next time


@dataclass(frozen=True)
class EarningRule:
    """How people earn points by themselves, contributed to ``points.rules``.
    ``earn(ctx, state, now)`` gives what claiming it at ``now`` brings (None: nothing yet), from
    the ``state`` it returned last time (empty: never claimed). ``bonus(ctx, state, now)`` says how
    the amount is made, for people to see."""

    name: str  # "<namespace>.<name>"
    title: str
    kind: str
    earn: Callable[[ModuleContext, dict[str, Any], datetime], Earned | None]
    description: str = ""
    bonus: Callable[[ModuleContext, dict[str, Any], datetime], Bonus | None] | None = None


def edge_requirements(edge: EdgeInfo) -> list[str]:
    """Every member's client gets the points app, at the client's own version (V3-D3)."""
    return [f"{APP}=={edge.client_version}"] if edge.client_name == NICE_CLIENT else []


module = Module(
    namespace=contract.NAMESPACE,
    version=__version__,
    publisher="platform",
    org_api=">=3.1,<4",
    description="Wallets of points people earn, give and spend, with signed receipts",
    migrations=Path(__file__).parent / "migrations",
    org_relations=[contract.ISSUER],
    permissions={
        PERM_USE: {"org": "member"},
        PERM_GRANT: {"org": ["admin", contract.ISSUER.relation]},
        PERM_ADMIN: {"org": "admin"},
    },
    extension_points={"kinds": PointKind, "rules": EarningRule},
    edge_requirements=edge_requirements,
)


def wallet_id(owner: str) -> str:
    return str(uuid.uuid5(_NS, f"wallet/{owner}"))


def _utc(when: datetime) -> datetime:
    """SQLite gives times back without their zone: they are in UTC."""
    return when.replace(tzinfo=UTC) if when.tzinfo is None else when.astimezone(UTC)


def _url(value: str) -> str:
    return value.strip().rstrip("/")


class Wallet(OrgAggregate):
    """Created by its first points: a wallet nobody used has no events."""

    TOPIC = "points.Wallet"

    Granted = contract.WalletGranted
    Gave = contract.WalletGave
    Received = contract.WalletReceived
    Spent = contract.WalletSpent

    def _start_state(self) -> None:
        if not hasattr(self, "balances"):
            self.balances: dict[str, int] = {}
            self.earned: dict[str, int] = {}
            self.rest: dict[str, int] = {}
            self.rules: dict[str, dict[str, Any]] = {}
            self.spends: dict[tuple[str, str], Receipt] = {}

    def _add(self, kind: str, amount: int) -> None:
        self._start_state()
        self.balances[kind] = self.balances.get(kind, 0) + amount
        if amount > 0:
            self.earned[kind] = self.earned.get(kind, 0) + amount

    @event(Granted)
    def _granted(
        self,
        owner: str,
        kind: str,
        amount: int,
        rule: str = "",
        state: dict[str, int | str] | None = None,
        reason: str = "",
    ) -> None:
        self._add(kind, amount)
        if rule:
            self.rules[rule] = dict(state or {})

    @event(Gave)
    def _gave(self, owner: str, kind: str, amount: int, to: str) -> None:
        self._add(kind, -amount)

    @event(Received)
    def _received(self, owner: str, sender: str, kind: str, amount: int, got_kind: str, got: int, rest: int) -> None:
        self._add(got_kind, got)
        self.rest[kind] = rest

    @event(Spent)
    def _spent(self, owner: str, kind: str, amount: int, org: str, app: str, reference: str) -> None:
        self._add(kind, -amount)
        self.spends[(org, reference)] = Receipt(owner=owner, kind=kind, amount=amount, app=app, reference=reference)


module.aggregate(Wallet, read_permission=PERM_ADMIN)


# -- helpers --------------------------------------------------------------------------------------


def _kinds(ctx: ModuleContext) -> dict[str, PointKind]:
    return {k.name: k for k in ctx.contributions("kinds")}


def _kind(ctx: ModuleContext, name: str) -> PointKind:
    found = _kinds(ctx).get(name)
    if found is None:
        raise CommandRejected(f"this points org has no {name!r} points")
    return found


def _wallet(ctx: ModuleContext, owner: str) -> Wallet:
    try:
        found = ctx.load(Wallet, wallet_id(owner))
    except AggregateNotFound:
        found = Wallet.blank(wallet_id(owner))
    found._start_state()
    return found


def _person(ctx: CommandCtx | QueryCtx) -> str:
    """The caller, as every org names them. Points are people's: not services', not orgs'."""
    if ctx.principal.kind != "user":
        raise CommandRejected("only a person has a wallet: grant points to people instead")
    return ctx.principal.actor


def _take(wallet: Wallet, kind: PointKind, amount: int) -> None:
    has = wallet.balances.get(kind.name, 0)
    if has < amount:
        raise CommandRejected(
            f"not enough {kind.title.lower()}: you have {has}, this needs {amount}", reason=NOT_ENOUGH
        )


def _same_issuer(ctx: CommandCtx, to: str) -> None:
    """A person of another identity provider can never open the wallet: refuse, don't lose points."""
    issuer = ctx.module.issuer
    if not to.startswith(issuer + "|"):
        raise CommandRejected(f"{to.partition('|')[0]} is not where the people of this points org sign in ({issuer})")


# -- commands ----------------------------------------------------------------------------------------


@module.command(contract.claim, aggregate=Wallet, permission=PERM_USE)
def claim(ctx: CommandCtx, payload: Claim) -> Wallet:
    """Earn what a rule gives now."""
    owner = _person(ctx)
    rule = next((r for r in ctx.module.contributions("rules") if r.name == payload.rule), None)
    if rule is None:
        raise CommandRejected(f"this points org has no earning rule {payload.rule!r}")
    wallet = _wallet(ctx.module, owner)
    earned = rule.earn(ctx.module, dict(wallet.rules.get(rule.name, {})), datetime.now(UTC))
    if earned is None or earned.amount <= 0:
        raise CommandRejected(f"{rule.title}: nothing to earn for now", reason=TOO_EARLY)
    wallet._granted(owner=owner, kind=rule.kind, amount=earned.amount, rule=rule.name, state=earned.state, reason="")
    return wallet


@module.command(contract.give, aggregate=Wallet, permission=PERM_USE)
def give(ctx: CommandCtx, payload: Give) -> Wallet:
    owner = _person(ctx)
    kind = _kind(ctx.module, payload.kind)
    if kind.gives is None:
        raise CommandRejected(f"{kind.title} cannot be given")
    if payload.to == owner:
        raise CommandRejected(f"{kind.title} is for someone else: you cannot give it to yourself")
    _same_issuer(ctx, payload.to)
    wallet = _wallet(ctx.module, owner)
    _take(wallet, kind, payload.amount)
    wallet._gave(owner=owner, kind=kind.name, amount=payload.amount, to=payload.to)
    return wallet


@module.command(contract.receive, aggregate=Wallet, permission=PERM_SYSTEM)
def receive(ctx: CommandCtx, payload: Receive) -> Wallet:
    kind = _kind(ctx.module, payload.kind)
    got_kind = _kind(ctx.module, kind.gives or kind.name)
    wallet = _wallet(ctx.module, payload.owner)
    per = max(1, kind.per(ctx.module))
    got, rest = divmod(wallet.rest.get(kind.name, 0) + payload.amount, per)
    wallet._received(
        owner=payload.owner,
        sender=payload.sender,
        kind=kind.name,
        amount=payload.amount,
        got_kind=got_kind.name,
        got=got,
        rest=rest,
    )
    return wallet


@module.reaction("points.Wallet.Gave")
def deliver(ctx: ReactionCtx, ev: StoredEvent) -> None:
    ctx.dispatch(
        "points.Wallet",
        "receive",
        Receive(owner=ev.data["to"], sender=ev.data["owner"], kind=ev.data["kind"], amount=ev.data["amount"]),
    )


@module.command(contract.spend, aggregate=Wallet, permission=PERM_USE)
def spend(ctx: CommandCtx, payload: Spend) -> Wallet:
    """Pay ``org`` for ``reference``. Asked again for the same one: already paid, nothing is taken."""
    owner = _person(ctx)
    kind = _kind(ctx.module, payload.kind)
    org = _url(payload.org)
    wallet = _wallet(ctx.module, owner)
    paid = wallet.spends.get((org, payload.reference))
    if paid is not None:
        if (paid.kind, paid.amount, paid.app) != (kind.name, payload.amount, payload.app):
            raise CommandRejected(f"{payload.reference} was already paid, with {paid.amount} {paid.kind}")
        return wallet
    _take(wallet, kind, payload.amount)
    wallet._spent(
        owner=owner, kind=kind.name, amount=payload.amount, org=org, app=payload.app, reference=payload.reference
    )
    return wallet


@module.command(contract.grant, aggregate=Wallet, permission=PERM_GRANT)
def grant(ctx: CommandCtx, payload: Grant) -> Wallet:
    """An issuer's points to a person: a person, a service or a linked org may be an issuer."""
    kind = _kind(ctx.module, payload.kind)
    _same_issuer(ctx, payload.to)
    wallet = _wallet(ctx.module, payload.to)
    wallet._granted(owner=payload.to, kind=kind.name, amount=payload.amount, rule="", state={}, reason=payload.reason)
    return wallet


# -- history -------------------------------------------------------------------------------------------

metadata = MetaData()
moves = Table(
    "points_moves",
    metadata,
    Column("position", BigInteger, primary_key=True, autoincrement=False),
    Column("wallet", String(36), nullable=False, index=True),
    Column("at", DateTime(timezone=True), nullable=False),
    Column("kind", String(64), nullable=False),
    Column("amount", Integer, nullable=False),
    Column("what", String(16), nullable=False),
    Column("other", String(500), nullable=False),
    Column("org", String(500), nullable=False),
    Column("given", Integer, nullable=False),
    Column("app", String(100), nullable=False),
    Column("reference", String(200), nullable=False),
    Column("rule", String(100), nullable=False),
    Column("reason", String(200), nullable=False),
)


class Moves(Projection):
    """What went in and out of each wallet."""

    name = "points.moves"
    metadata = metadata
    holds_personal_data = False
    event_types = frozenset(
        {"points.Wallet.Granted", "points.Wallet.Gave", "points.Wallet.Received", "points.Wallet.Spent"}
    )

    def handle(self, conn: Any, ev: StoredEvent) -> None:
        d, what = ev.data, ev.event_type.rsplit(".", 1)[1]
        row: dict[str, Any] = {"kind": d["kind"], "amount": d["amount"], "given": 0}
        row |= {"other": "", "org": "", "app": "", "reference": ""}
        if what == "Granted":
            row["what"] = "earned" if d.get("rule") else "granted"
        elif what == "Gave":
            row.update(what="gave", amount=-d["amount"], other=d["to"])
        elif what == "Received":
            row.update(what="received", kind=d["got_kind"], amount=d["got"], given=d["amount"], other=d["sender"])
        else:
            row.update(what="spent", amount=-d["amount"], org=d["org"], app=d["app"], reference=d["reference"])
        conn.execute(
            insert(moves).values(
                position=ev.position,
                wallet=ev.stream_id,
                at=ev.occurred_at,
                rule=d.get("rule", ""),
                reason=d.get("reason", ""),
                **row,
            )
        )


module.projection(Moves())


# -- queries --------------------------------------------------------------------------------------------


@module.query(contract.kinds, permission=PERM_USE)
def kinds(ctx: QueryCtx, params: NoParams) -> list[KindInfo]:
    return [
        KindInfo(
            name=k.name,
            title=k.title,
            icon=k.icon,
            description=k.description,
            gives=k.gives,
            per=max(1, k.per(ctx.module)),
            verb=k.verb or k.title,
            past=k.past or k.title,
            public=k.public,
        )
        for k in _kinds(ctx.module).values()
    ]


def _balances(ctx: ModuleContext, wallet: Wallet, *, public_only: bool = False) -> dict[str, Balance]:
    return {
        k.name: Balance(
            kind=k.name,
            amount=wallet.balances.get(k.name, 0),
            earned=wallet.earned.get(k.name, 0),
            rest=0 if public_only else wallet.rest.get(k.name, 0),
        )
        for k in _kinds(ctx).values()
        if k.public or not public_only
    }


@module.query(contract.wallet, permission=PERM_USE)
def wallet(ctx: QueryCtx, params: NoParams) -> WalletInfo:
    """The caller's wallet, always up to date (read from its events)."""
    owner = _person(ctx)
    found = _wallet(ctx.module, owner)
    rules, now = [], datetime.now(UTC)
    for rule in ctx.module.contributions("rules"):
        state = dict(found.rules.get(rule.name, {}))
        earned = rule.earn(ctx.module, state, now)
        bonus = rule.bonus(ctx.module, state, now) if rule.bonus is not None else None
        rules.append(
            RuleInfo(
                name=rule.name,
                title=rule.title,
                description=rule.description,
                kind=rule.kind,
                available=earned.amount if earned else 0,
                state=state,
                base=bonus.base if bonus else 0,
                times=bonus.times if bonus else 1,
                most_times=bonus.most if bonus else 0,
                times_title=bonus.title if bonus else "",
                times_help=bonus.help if bonus else "",
            )
        )
    return WalletInfo(owner=owner, balances=_balances(ctx.module, found), rules=rules)


@module.query(contract.history, permission=PERM_USE)
def history(ctx: QueryCtx, params: HistoryParams) -> HistoryPage:
    mine = moves.c.wallet == wallet_id(_person(ctx))
    stmt, older = select(moves).where(mine), None
    if params.since is not None:
        since = _utc(params.since)
        stmt = stmt.where(moves.c.at >= since)
        older = ctx.conn.execute(select(func.max(moves.c.at)).where(mine, moves.c.at < since)).scalar_one()
    if params.until is not None:
        stmt = stmt.where(moves.c.at < _utc(params.until))
    if params.before is not None:
        stmt = stmt.where(moves.c.position < params.before)
    rows = ctx.conn.execute(stmt.order_by(moves.c.position.desc()).limit(params.limit + 1)).all()
    page, more = rows[: params.limit], len(rows) > params.limit
    names = ctx.module.actor_names(r.other for r in page if r.other)
    return HistoryPage(
        moves=[
            Move(
                at=_utc(r.at),
                kind=r.kind,
                amount=r.amount,
                what=r.what,
                other=r.other,
                other_name=names.get(r.other, ""),
                given=r.given,
                org=r.org,
                app=r.app,
                reference=r.reference,
                rule=r.rule,
                reason=r.reason,
            )
            for r in page
        ],
        next=page[-1].position if more else None,
        older=_utc(older) if older is not None else None,
    )


@module.query(contract.receipt, permission=PERM_USE)
def receipt(ctx: QueryCtx, params: ReceiptParams) -> ReceiptAnswer:
    """What the caller paid ``org`` for ``reference``, signed for that org."""
    org = _url(params.org)
    paid = _wallet(ctx.module, _person(ctx)).spends.get((org, params.reference))
    return ReceiptAnswer(token=ctx.module.sign_statement(org, paid.model_dump()) if paid is not None else None)


@module.query(contract.scores, permission=PERM_USE)
def scores(ctx: QueryCtx, params: ScoresParams) -> dict[str, dict[str, Balance]]:
    """What anyone may know of people: their public kinds (trust)."""
    return {p: _balances(ctx.module, _wallet(ctx.module, p), public_only=True) for p in params.people}


__all__ = ["Bonus", "EarningRule", "Earned", "PointKind", "module", "wallet_id"]
