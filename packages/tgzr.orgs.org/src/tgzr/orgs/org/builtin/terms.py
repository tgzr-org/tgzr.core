"""Built-in ``terms`` module: terms of use members agree to (V3-D78, talky.md).

* **Terms** (``terms.Terms``, one stream per name) hold a title, a markdown text
  and a version. ``edit`` with a new text raises the version, so agreements to
  the old one stop counting. Org admins (``terms:manage``) create, edit and
  retire terms.
* **Built-in terms** (``BUILTIN_TERMS`` in the contract, ``uploaded_images``)
  exist without events at version 1. An admin's first edit starts their stream
  at version 2. They cannot be retired.
* **Agreements** (``terms.Agreement``, one stream per member and terms) record
  each version a member agreed to: kept as proof. Their access object is
  ``user:<member>``, so the event stream delivers them to that member only.
* **Modules require an agreement** with :func:`require_agreement` in a command
  handler: ``CommandRejected`` with the reason ``agreement_required`` when the
  caller has not agreed to the current version. Retired terms require nothing.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Boolean, Column, DateTime, Integer, MetaData, String, Table, Text, delete, insert, select, update
from tgzr.orgs.contract import NoParams, OrgRelationRef
from tgzr.orgs.contract.builtins import terms as contract
from tgzr.orgs.contract.builtins.terms import (
    AGREEMENT_REQUIRED,
    BUILTIN_TERMS,
    Agree,
    CreateTerms,
    EditTerms,
    NameParams,
    TermsRow,
    TermsStatus,
)
from tgzr.orgs.eventstore import AggregateNotFound
from tgzr.orgs.org.auth import AUTHENTICATED
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    Module,
    OrgAggregate,
    Projection,
    QueryCtx,
    StoredEvent,
    event,
)

NAMESPACE = "terms"
PERM_READ = "terms:read"
PERM_MANAGE = "terms:manage"
PROJECTION = "terms.terms"

_NS = uuid.UUID("0d6f3c1e-7b0e-4d78-9a3e-5e1c2f4a7b78")

# V3-D84: who writes the terms without being an org admin.
MANAGER = OrgRelationRef(
    NAMESPACE, "manager", title="Terms managers", description="Create and edit the terms members agree to."
)

module = Module(
    namespace=NAMESPACE,
    version="1.0.0",
    publisher="tgzr.orgs.org",
    description="Terms of use members agree to (built in)",
    org_relations=[MANAGER],
    permissions={PERM_READ: {"org": "member"}, PERM_MANAGE: {"org": ["admin", MANAGER.relation]}},
)


def terms_stream_id(name: str) -> str:
    return str(uuid.uuid5(_NS, f"terms|{name}"))


def agreement_stream_id(member: str, name: str) -> str:
    return str(uuid.uuid5(_NS, f"agreement|{member}|{name}"))


class Terms(OrgAggregate):
    TOPIC = "terms.Terms"

    name: str = ""
    title: str = ""
    text: str = ""
    terms_version: int = 0
    retired: bool = False

    class Set(OrgAggregate.Event):
        TOPIC = "terms.Terms.Set"
        name: str
        title: str
        text: str
        terms_version: int

    class Retired(OrgAggregate.Event):
        TOPIC = "terms.Terms.Retired"
        name: str

    @event(Set)
    def _set(self, name: str, title: str, text: str, terms_version: int) -> None:
        self.name, self.title, self.text, self.terms_version = name, title, text, terms_version
        self.retired = False

    @event(Retired)
    def _retire(self, name: str) -> None:
        self.retired = True


class Agreement(OrgAggregate):
    TOPIC = "terms.Agreement"
    OWNER_READABLE = True

    member: str = ""
    name: str = ""
    terms_version: int = 0

    class Agreed(OrgAggregate.Event):
        TOPIC = "terms.Agreement.Agreed"
        member: str
        name: str
        terms_version: int

    def access_object(self) -> str:
        return f"user:{self.member}"

    @event(Agreed)
    def _agree(self, member: str, name: str, terms_version: int) -> None:
        self.member, self.name, self.terms_version = member, name, terms_version


module.aggregate(Terms, read_permission=PERM_READ)
module.aggregate(Agreement, read_permission=PERM_MANAGE)


# -- projection -----------------------------------------------------------------------------

metadata = MetaData()
terms_table = Table(
    "terms_terms",
    metadata,
    Column("name", String(64), primary_key=True),
    Column("title", String(200), nullable=False),
    Column("text", Text, nullable=False),
    Column("version", Integer, nullable=False),
    Column("retired", Boolean, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)
agreements_table = Table(
    "terms_agreements",
    metadata,
    Column("member", String(64), primary_key=True),
    Column("name", String(64), primary_key=True),
    Column("version", Integer, nullable=False),
    Column("agreed_at", DateTime(timezone=True), nullable=False),
)


class TermsProjection(Projection):
    name = PROJECTION
    metadata = metadata
    event_types = frozenset({"terms.Terms.Set", "terms.Terms.Retired", "terms.Agreement.Agreed"})

    def handle(self, conn: Any, ev: StoredEvent) -> None:
        d = ev.data
        match ev.event_type:
            case "terms.Terms.Set":
                t = terms_table
                values = {
                    "title": d["title"],
                    "text": d["text"],
                    "version": d["terms_version"],
                    "retired": False,
                    "updated_at": ev.occurred_at,
                }
                conn.execute(delete(t).where(t.c.name == d["name"]))
                conn.execute(insert(t).values(name=d["name"], **values))
            case "terms.Terms.Retired":
                t = terms_table
                conn.execute(update(t).where(t.c.name == d["name"]).values(retired=True, updated_at=ev.occurred_at))
            case "terms.Agreement.Agreed":
                a = agreements_table
                conn.execute(delete(a).where(a.c.member == d["member"], a.c.name == d["name"]))
                conn.execute(
                    insert(a).values(
                        member=d["member"], name=d["name"], version=d["terms_version"], agreed_at=ev.occurred_at
                    )
                )


module.projection(TermsProjection())


# -- reading --------------------------------------------------------------------------------


def _row(conn: Any, name: str) -> TermsRow | None:
    t = terms_table
    r = conn.execute(select(t).where(t.c.name == name)).first()
    if r is not None:
        return TermsRow(
            name=r.name,
            title=r.title,
            text=r.text,
            version=r.version,
            builtin=name in BUILTIN_TERMS,
            retired=r.retired,
            updated_at=r.updated_at,
        )
    if name in BUILTIN_TERMS:
        title, text = BUILTIN_TERMS[name]
        return TermsRow(name=name, title=title, text=text, version=1, builtin=True, retired=False, updated_at=None)
    return None


def _agreed_version(conn: Any, member: str | None, name: str) -> int | None:
    if member is None:
        return None
    a = agreements_table
    return conn.execute(select(a.c.version).where(a.c.member == member, a.c.name == name)).scalar()


def _last_event(ctx: CommandCtx, stream_id: str, types: list[str]) -> StoredEvent | None:
    """The newest of those events in a stream, from the log (``require_agreement`` runs in other
    modules' commands: they read events, never load another module's aggregates)."""
    from tgzr.orgs.eventstore import EventFilter

    found = ctx.module.read_events(
        after=0, limit=100_000, filter=EventFilter.of(event_types=types, stream_ids=[stream_id])
    )
    return found[-1] if found else None


def _current_from_events(ctx: CommandCtx, name: str) -> tuple[int, bool] | None:
    """(version, retired) from the terms' stream, so a command never reads a lagging projection."""
    last = _last_event(ctx, terms_stream_id(name), ["terms.Terms.Set", "terms.Terms.Retired"])
    if last is None:
        return (1, False) if name in BUILTIN_TERMS else None
    if last.event_type == "terms.Terms.Retired":
        prev = _last_event(ctx, terms_stream_id(name), ["terms.Terms.Set"])
        return (prev.data["terms_version"] if prev else 1), True
    return last.data["terms_version"], False


def require_agreement(ctx: CommandCtx, name: str) -> None:
    """Refuse the command unless the calling member agreed to the current version of ``name``
    (V3-D78). Services are not members and are never asked. Retired terms require nothing."""
    member = ctx.member_id
    if member is None:
        return
    current = _current_from_events(ctx, name)
    if current is None:
        raise CommandRejected(f"no terms named {name!r}")
    version, retired = current
    if retired:
        return
    last = _last_event(ctx, agreement_stream_id(member, name), ["terms.Agreement.Agreed"])
    agreed = last.data["terms_version"] if last is not None else 0
    if agreed != version:
        raise CommandRejected(f"agree to the terms {name!r} (version {version}) first", reason=AGREEMENT_REQUIRED)


# -- commands -------------------------------------------------------------------------------


def _load_or_blank(ctx: CommandCtx, name: str) -> Terms:
    try:
        return ctx.load(Terms, terms_stream_id(name))
    except AggregateNotFound:
        return Terms.blank(terms_stream_id(name))


@module.command(contract.create_terms, aggregate=Terms, permission=PERM_MANAGE, creates=True)
def create_terms(ctx: CommandCtx, payload: CreateTerms) -> Terms:
    """New terms, at version 1. Refused for a name in use (built-in ones included)."""
    agg = _load_or_blank(ctx, payload.name)
    if agg.version > 0 or payload.name in BUILTIN_TERMS:
        raise CommandRejected(f"terms {payload.name!r} exist already: edit them")
    agg._set(name=payload.name, title=payload.title, text=payload.text, terms_version=1)
    return agg


@module.command(contract.edit_terms, aggregate=Terms, permission=PERM_MANAGE, creates=True)
def edit_terms(ctx: CommandCtx, payload: EditTerms) -> Terms:
    """Change the title or the text. A new text raises the version; a retired terms comes back."""
    agg = _load_or_blank(ctx, payload.name)
    if agg.version == 0:
        if payload.name not in BUILTIN_TERMS:
            raise CommandRejected(f"no terms named {payload.name!r}: create them")
        title, text, version = *BUILTIN_TERMS[payload.name], 1
    else:
        title, text, version = agg.title, agg.text, agg.terms_version
    changed = payload.title != title or payload.text != text
    if payload.text != text:
        version += 1
    if changed or agg.retired:
        agg._set(name=payload.name, title=payload.title, text=payload.text, terms_version=version)
    return agg


@module.command(contract.retire_terms, aggregate=Terms, permission=PERM_MANAGE, creates=True)
def retire_terms(ctx: CommandCtx, payload: NameParams) -> Terms:
    """Stop requiring the terms. Built-in terms cannot be retired."""
    if payload.name in BUILTIN_TERMS:
        raise CommandRejected(f"{payload.name!r} are built-in terms: edit them instead of retiring them")
    agg = _load_or_blank(ctx, payload.name)
    if agg.version == 0:
        raise CommandRejected(f"no terms named {payload.name!r}")
    if not agg.retired:
        agg._retire(name=payload.name)
    return agg


@module.command(contract.agree, aggregate=Agreement, permission=AUTHENTICATED, creates=True)
def agree(ctx: CommandCtx, payload: Agree) -> Agreement:
    """The calling member agrees to a version of the terms; refused when it is not the current one."""
    member = ctx.member_id
    if member is None:
        raise CommandRejected("only members agree to terms")
    current = _current_from_events(ctx, payload.name)
    if current is None:
        raise CommandRejected(f"no terms named {payload.name!r}")
    if payload.version != current[0]:
        raise CommandRejected(f"the terms {payload.name!r} are at version {current[0]}: read them again")
    sid = agreement_stream_id(member, payload.name)
    try:
        agg = ctx.load(Agreement, sid)
    except AggregateNotFound:
        agg = Agreement.blank(sid)
    if agg.terms_version != payload.version:
        agg._agree(member=member, name=payload.name, terms_version=payload.version)
    return agg


# -- queries --------------------------------------------------------------------------------


@module.query(contract.list_terms, permission=AUTHENTICATED)
def list_terms(ctx: QueryCtx, params: NoParams) -> list[TermsRow]:
    """Every terms, built-in ones included, retired ones last."""
    t = terms_table
    names = {r.name for r in ctx.conn.execute(select(t.c.name))} | set(BUILTIN_TERMS)
    rows = [r for n in names if (r := _row(ctx.conn, n)) is not None]
    return sorted(rows, key=lambda r: (r.retired, r.name))


@module.query(contract.get, permission=AUTHENTICATED)
def get(ctx: QueryCtx, params: NameParams) -> TermsRow:
    row = _row(ctx.conn, params.name)
    if row is None:
        raise AggregateNotFound(params.name)
    return row


@module.query(contract.status, permission=AUTHENTICATED)
def status(ctx: QueryCtx, params: NameParams) -> TermsStatus:
    """The current version and the caller's agreement."""
    row = _row(ctx.conn, params.name)
    if row is None:
        raise AggregateNotFound(params.name)
    agreed = _agreed_version(ctx.conn, ctx.member_id, params.name)
    return TermsStatus(
        name=row.name, version=row.version, agreed_version=agreed, agreed=row.retired or agreed == row.version
    )


__all__ = ["module", "require_agreement", "terms_stream_id"]
