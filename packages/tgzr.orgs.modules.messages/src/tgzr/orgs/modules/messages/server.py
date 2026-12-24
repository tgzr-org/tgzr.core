"""messages, org side (needs ``tgzr.orgs.modules.messages[org]``), V3-D45.

* ``messages.Message`` is the sender's copy: immutable, its events readable by the sender only
  (``user:<member>``), its subject and body encrypted for the sender.
* ``messages.Delivery`` is a recipient's copy (one per recipient, id from the message and the
  recipient): the content encrypted for the recipient, the read state, first read time,
  category and archived flag; its events readable by the recipient only.
* ``send`` resolves the recipients (groups expanded, through the access memberships) and
  records them; the reaction on ``Message.Sent`` delivers to each with ``deliver``, a command
  only the module itself may run (``messages:deliver``).
* The inbox, outbox, counts and searches are the ``messages.mailboxes`` projection's tables.
* ``attention`` (the desktop badge): unread, not archived.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    and_,
    func,
    insert,
    or_,
    select,
    update,
)
from tgzr.orgs.contract import NoParams
from tgzr.orgs.eventstore import AggregateNotFound
from tgzr.orgs.org.members import org_members
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    EdgeInfo,
    Module,
    NoPayload,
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
    PERM_DELIVER,
    PERM_READ,
    PERM_SEND,
    PERM_SEND_UI,
    DeliveryRow,
    InboxParams,
    MessageFilter,
    OutboxParams,
    Receipt,
    SendMessage,
    SentRow,
    UnreadCounts,
)

NICE_CLIENT = "tgzr.edge.nice_client"
APP = "tgzr.edge.nice_apps.messages"
_ID_NAMESPACE = uuid.UUID("6d0b5a3e-2f7c-4e8e-9a51-3c4b2a1d9e70")


def edge_requirements(edge: EdgeInfo) -> list[str]:
    """Every member's client gets the messages app, at the client's own version (V3-D3)."""
    if edge.client_name != NICE_CLIENT:
        return []
    return [f"{APP}=={edge.client_version}"]


module = Module(
    namespace=contract.NAMESPACE,
    version=__version__,  # the lockstep version (V3-D3)
    publisher="platform",
    org_api=">=3,<4",
    description="Messages between the members of the org: inboxes, outboxes, read receipts",
    migrations=Path(__file__).parent / "migrations",
    # Every member reads their own mailboxes and sends plain messages (each command and query
    # only reaches the caller's own copies); remote UI bodies (messages:send_ui) are for
    # org admins and the holders of messages:ui_sender (apps, services).
    org_relations=[contract.UI_SENDER, contract.MANAGER],
    permissions={
        PERM_READ: {"org": "member"},
        PERM_SEND: {"org": "member"},
        PERM_SEND_UI: {"org": ["admin", contract.UI_SENDER.relation]},
        "messages:admin": {"org": ["admin", contract.MANAGER.relation]},
    },
    edge_requirements=edge_requirements,
)


# -- aggregates ---------------------------------------------------------------------------


class Message(OrgAggregate):
    TOPIC = "messages.Message"
    OWNER_READABLE = True  # events readable by their user: object, nobody else (but admins of events)

    Sent = contract.MessageSent

    def access_object(self) -> str:
        return f"user:{self.sender}"

    @event(Sent)
    def __init__(
        self,
        sender: str,
        to: list[str],
        recipients: list[str],
        subject: str,
        body: str,
        body_format: str = "text",
        tags: list[str] | None = None,
        entity_id: str | None = None,
        in_reply_to: str | None = None,
        sender_label: str = "",
    ) -> None:
        self.sender = sender
        self.sender_label = sender_label
        self.recipients = list(recipients)
        self.subject, self.body, self.body_format = subject, body, body_format
        self.tags = list(tags or [])
        self.entity_id, self.in_reply_to = entity_id, in_reply_to


class Delivery(OrgAggregate):
    TOPIC = "messages.Delivery"
    OWNER_READABLE = True

    Delivered = contract.DeliveryDelivered
    Read = contract.DeliveryRead
    Unread = contract.DeliveryUnread
    Categorized = contract.DeliveryCategorized
    Archived = contract.DeliveryArchived
    Unarchived = contract.DeliveryUnarchived

    @staticmethod
    def create_id(message_id: str, recipient: str) -> uuid.UUID:
        return delivery_id(message_id, recipient)

    def access_object(self) -> str:
        return f"user:{self.recipient}"

    @event(Delivered)
    def __init__(
        self,
        recipient: str,
        message_id: str,
        sender: str,
        subject: str,
        body: str,
        body_format: str = "text",
        tags: list[str] | None = None,
        entity_id: str | None = None,
        in_reply_to: str | None = None,
        sender_label: str = "",
    ) -> None:
        self.recipient = recipient
        self.message_id = message_id
        self.read = False
        self.category = ""
        self.archived = False

    @event(Read)
    def _read(self) -> None:
        self.read = True

    @event(Unread)
    def _unread(self) -> None:
        self.read = False

    @event(Categorized)
    def _categorize(self, category: str) -> None:
        self.category = category

    @event(Archived)
    def _archive(self) -> None:
        self.archived = True

    @event(Unarchived)
    def _unarchive(self) -> None:
        self.archived = False


def delivery_id(message_id: str, recipient: str) -> uuid.UUID:
    """A recipient's delivery of a message: the same id however often it is delivered."""
    return uuid.uuid5(_ID_NAMESPACE, f"{message_id}/{recipient}")


module.aggregate(Message, read_permission="messages:admin")
module.aggregate(Delivery, read_permission="messages:admin")


# -- who --------------------------------------------------------------------------------------


def _member_id(ctx: CommandCtx | QueryCtx) -> str:
    member = ctx.member_id
    if member is None:
        raise CommandRejected("messages are for org members, and this caller is not one")
    return member


def _sender(ctx: CommandCtx) -> str:
    """The sender: a member's id, or ``service:<subject>`` for a service."""
    if ctx.principal.kind == "service":
        return f"service:{ctx.principal.subject}"
    return _member_id(ctx)


def _recipients(ctx: CommandCtx, to: list[str]) -> list[str]:
    """Member ids to deliver to: the members named (active ones only) and the groups' members."""
    members = [t.removeprefix("member:") for t in to if t.startswith("member:")]
    active = ctx.module.active_members(members)
    missing = [m for m in members if m not in active]
    if missing:
        raise CommandRejected(f"not active members of this org: {missing}")
    out = list(dict.fromkeys(members))
    for t in to:
        if t.startswith("group:"):
            found = ctx.module.group_members(t.removeprefix("group:"))
            if not found:
                raise CommandRejected(f"{t} has no active member")
            out += sorted(found - set(out))
    if not out:
        raise CommandRejected("nobody to deliver to")
    return out


# -- commands ---------------------------------------------------------------------------------


@module.command(contract.send, aggregate=Message, permission=PERM_SEND)
def send(ctx: CommandCtx, payload: SendMessage) -> Message:
    """Send a message to members and groups; delivered to each by the module's reaction."""
    if payload.body_format == "remote_ui":
        if not ctx.module.allows(ctx.principal, PERM_SEND_UI):
            raise CommandRejected(f"a remote UI body needs the permission {PERM_SEND_UI} (apps and services)")
        from tgzr.libs.nice.tools.remote_ui import RemoteUI, RemoteUIError, validate

        try:
            validate(json.loads(payload.body), RemoteUI.catalog())
        except (ValueError, RemoteUIError) as e:
            raise CommandRejected(f"the body is not a valid remote UI document: {e}") from None
    return Message(
        sender=_sender(ctx),
        sender_label=payload.sender_label,
        to=payload.to,
        recipients=_recipients(ctx, payload.to),
        subject=payload.subject,
        body=payload.body,
        body_format=payload.body_format,
        tags=payload.tags,
        entity_id=payload.entity_id,
        in_reply_to=payload.in_reply_to,
    )


@module.command(contract.deliver, aggregate=Delivery, permission=PERM_DELIVER)
def deliver(ctx: CommandCtx, payload: contract.Deliver) -> Delivery:
    """The module's reaction only: a recipient's copy of a message."""
    message = ctx.load(Message, payload.message_id)
    if payload.recipient not in message.recipients:
        raise CommandRejected(f"{payload.recipient} is not a recipient of {payload.message_id}")
    return Delivery(
        recipient=payload.recipient,
        message_id=payload.message_id,
        sender=message.sender,
        sender_label=message.sender_label,
        subject=message.subject,
        body=message.body,
        body_format=message.body_format,
        tags=message.tags,
        entity_id=message.entity_id,
        in_reply_to=message.in_reply_to,
    )


def _mine(ctx: CommandCtx, delivery: Delivery) -> None:
    if delivery.recipient != _member_id(ctx):
        raise AggregateNotFound(str(delivery.id))  # the same answer as for an id that does not exist


@module.command(contract.mark_read, aggregate=Delivery, permission=PERM_READ)
def mark_read(ctx: CommandCtx, delivery: Delivery, payload: NoPayload) -> None:
    _mine(ctx, delivery)
    if not delivery.read:
        delivery._read()


@module.command(contract.mark_unread, aggregate=Delivery, permission=PERM_READ)
def mark_unread(ctx: CommandCtx, delivery: Delivery, payload: NoPayload) -> None:
    _mine(ctx, delivery)
    if delivery.read:
        delivery._unread()


@module.command(contract.set_category, aggregate=Delivery, permission=PERM_READ)
def set_category(ctx: CommandCtx, delivery: Delivery, payload: contract.SetCategory) -> None:
    _mine(ctx, delivery)
    category = payload.category.strip()
    if category != delivery.category:
        delivery._categorize(category=category)


@module.command(contract.archive, aggregate=Delivery, permission=PERM_READ)
def archive(ctx: CommandCtx, delivery: Delivery, payload: NoPayload) -> None:
    _mine(ctx, delivery)
    if not delivery.archived:
        delivery._archive()


@module.command(contract.unarchive, aggregate=Delivery, permission=PERM_READ)
def unarchive(ctx: CommandCtx, delivery: Delivery, payload: NoPayload) -> None:
    _mine(ctx, delivery)
    if delivery.archived:
        delivery._unarchive()


# -- the fan-out ----------------------------------------------------------------------------


@module.reaction("messages.Message.Sent")
def fan_out(ctx: ReactionCtx, ev: StoredEvent) -> None:
    """Deliver a sent message to each recipient (a retry skips those already delivered)."""
    for recipient in ev.data.get("recipients") or []:
        try:
            ctx.load(Delivery, str(delivery_id(ev.stream_id, recipient)))
            continue  # delivered by an earlier attempt
        except AggregateNotFound:
            pass
        ctx.dispatch("messages.Delivery", "deliver", {"message_id": ev.stream_id, "recipient": recipient})


# -- projection -------------------------------------------------------------------------------

metadata = MetaData()
deliveries = Table(
    "messages_deliveries",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("message_id", String(36), nullable=False, index=True),
    Column("recipient", String(64), nullable=False, index=True),
    Column("sender", String(300), nullable=False),
    Column("sender_label", String(100), nullable=False),
    Column("subject", String, nullable=True),  # None once erased
    Column("body", String, nullable=True),
    Column("body_format", String(16), nullable=False),
    Column("tags", JSON, nullable=False),
    Column("entity_id", String(36), nullable=True),
    Column("in_reply_to", String(36), nullable=True),
    Column("sent_at", DateTime(timezone=True), nullable=False),
    Column("read", Boolean, nullable=False),
    Column("first_read_at", DateTime(timezone=True), nullable=True),
    Column("category", String(60), nullable=False),
    Column("archived", Boolean, nullable=False),
    Column("version", Integer, nullable=False),
)
sent_messages = Table(
    "messages_sent",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("sender", String(300), nullable=False, index=True),
    Column("to", JSON, nullable=False),
    Column("recipients", JSON, nullable=False),
    Column("subject", String, nullable=True),
    Column("body", String, nullable=True),
    Column("body_format", String(16), nullable=False),
    Column("tags", JSON, nullable=False),
    Column("entity_id", String(36), nullable=True),
    Column("in_reply_to", String(36), nullable=True),
    Column("sent_at", DateTime(timezone=True), nullable=False),
)


class MailboxesProjection(Projection):
    name = "messages.mailboxes"
    metadata = metadata
    holds_personal_data = True  # subjects and bodies
    event_types = frozenset(
        {
            "messages.Message.Sent",
            "messages.Delivery.Delivered",
            "messages.Delivery.Read",
            "messages.Delivery.Unread",
            "messages.Delivery.Categorized",
            "messages.Delivery.Archived",
            "messages.Delivery.Unarchived",
        }
    )

    def handle(self, conn, ev: StoredEvent) -> None:
        d, s = deliveries, sent_messages
        data, v = ev.data, ev.stream_version
        row = d.c.id == ev.stream_id
        match ev.event_type:
            case "messages.Message.Sent":
                conn.execute(
                    insert(s).values(
                        id=ev.stream_id,
                        sender=data["sender"],
                        to=list(data.get("to") or []),
                        recipients=list(data.get("recipients") or []),
                        subject=data.get("subject"),
                        body=data.get("body"),
                        body_format=data.get("body_format", "text"),
                        tags=list(data.get("tags") or []),
                        entity_id=data.get("entity_id"),
                        in_reply_to=data.get("in_reply_to"),
                        sent_at=ev.occurred_at,
                    )
                )
            case "messages.Delivery.Delivered":
                conn.execute(
                    insert(d).values(
                        id=ev.stream_id,
                        message_id=data["message_id"],
                        recipient=data["recipient"],
                        sender=data["sender"],
                        sender_label=data.get("sender_label") or "",
                        subject=data.get("subject"),
                        body=data.get("body"),
                        body_format=data.get("body_format", "text"),
                        tags=list(data.get("tags") or []),
                        entity_id=data.get("entity_id"),
                        in_reply_to=data.get("in_reply_to"),
                        sent_at=ev.occurred_at,
                        read=False,
                        first_read_at=None,
                        category="",
                        archived=False,
                        version=v,
                    )
                )
            case "messages.Delivery.Read":
                conn.execute(
                    update(d)
                    .where(row)
                    .values(read=True, first_read_at=func.coalesce(d.c.first_read_at, ev.occurred_at), version=v)
                )
            case "messages.Delivery.Unread":
                conn.execute(update(d).where(row).values(read=False, version=v))
            case "messages.Delivery.Categorized":
                conn.execute(update(d).where(row).values(category=data.get("category", ""), version=v))
            case "messages.Delivery.Archived":
                conn.execute(update(d).where(row).values(archived=True, version=v))
            case "messages.Delivery.Unarchived":
                conn.execute(update(d).where(row).values(archived=False, version=v))


module.projection(MailboxesProjection())

# -- queries ----------------------------------------------------------------------------------

_PROJECTIONS = ("messages.mailboxes",)


def _like(text: str) -> str:
    return f"%{text.lower()}%"


def _filtered(q: Any, table: Table, f: MessageFilter, sender_name: Any) -> Any:
    if f.text:
        like = _like(f.text)
        q = q.where(
            or_(
                func.lower(func.coalesce(table.c.subject, "")).like(like),
                func.lower(func.coalesce(table.c.body, "")).like(like),
                func.lower(sender_name).like(like),
            )
        )
    if f.from_:
        q = q.where(func.lower(sender_name).like(_like(f.from_)))
    if f.subject:
        q = q.where(func.lower(func.coalesce(table.c.subject, "")).like(_like(f.subject)))
    if f.body:
        q = q.where(func.lower(func.coalesce(table.c.body, "")).like(_like(f.body)))
    for tag in f.tags:
        q = q.where(func.cast(table.c.tags, String).like(f"%{json.dumps(tag)}%"))
    if f.entity_id:
        q = q.where(table.c.entity_id == f.entity_id)
    return q


@module.query(contract.inbox, permission=PERM_READ, projections=_PROJECTIONS)
def inbox(ctx: QueryCtx, params: InboxParams) -> list[DeliveryRow]:
    """The caller's received messages, newest first."""
    d, m, f = deliveries, org_members, params.filter
    sender_name = func.coalesce(m.c.name, d.c.sender_label, d.c.sender)
    q = (
        select(d, sender_name.label("sender_name"))
        .select_from(d.outerjoin(m, m.c.id == d.c.sender))
        .where(d.c.recipient == _member_id(ctx))
    )
    q = _filtered(q, d, f, sender_name)
    if f.category is not None:
        q = q.where(d.c.category == f.category)
    if f.unread_only:
        q = q.where(d.c.read.is_(False))
    if not f.include_archived:
        q = q.where(d.c.archived.is_(False))
    q = q.order_by(d.c.sent_at.desc(), d.c.id).offset(params.offset).limit(params.limit)
    return [_delivery_row(r) for r in ctx.conn.execute(q)]


def _delivery_row(r: Any) -> DeliveryRow:
    data = dict(r._mapping)
    data.pop("version", None)
    data.pop("recipient", None)
    data.pop("sender_label", None)
    data["read"], data["archived"] = bool(data["read"]), bool(data["archived"])
    return DeliveryRow.model_validate(data)


@module.query(contract.delivery, permission=PERM_READ, projections=_PROJECTIONS)
def delivery(ctx: QueryCtx, params: contract.IdParams) -> DeliveryRow:
    d, m = deliveries, org_members
    sender_name = func.coalesce(m.c.name, d.c.sender_label, d.c.sender)
    q = (
        select(d, sender_name.label("sender_name"))
        .select_from(d.outerjoin(m, m.c.id == d.c.sender))
        .where(d.c.id == params.id, d.c.recipient == _member_id(ctx))
    )
    row = ctx.conn.execute(q).first()
    if row is None:
        raise AggregateNotFound(params.id)
    return _delivery_row(row)


def _sent_row(ctx: QueryCtx, r: Any, receipts: bool) -> SentRow:
    conn = ctx.conn
    data = dict(r._mapping)
    members = {t.removeprefix("member:") for t in data["to"] if t.startswith("member:")}
    names = ctx.module.member_names(members)
    data["to_names"] = [names.get(t.removeprefix("member:"), t) if t.startswith("member:") else t for t in data["to"]]
    data.pop("sender", None)
    recipients = data.pop("recipients", [])
    if receipts:
        d = deliveries
        rows = {r.recipient: r for r in conn.execute(select(d).where(d.c.message_id == data["id"]))}
        rnames = ctx.module.member_names(recipients)
        data["receipts"] = [
            Receipt(
                recipient=rid,
                name=str(rnames.get(rid) or rid),
                delivered_at=rows[rid].sent_at,
                first_read_at=rows[rid].first_read_at,
            )
            for rid in recipients
            if rid in rows
        ]
    return SentRow.model_validate(data)


@module.query(contract.outbox, permission=PERM_READ, projections=_PROJECTIONS)
def outbox(ctx: QueryCtx, params: OutboxParams) -> list[SentRow]:
    """The caller's sent messages, newest first (read-only)."""
    s, f = sent_messages, params.filter
    me = _member_id(ctx)
    q = select(s).where(s.c.sender == me)
    q = _filtered(q, s, f, func.coalesce(s.c.sender, ""))
    q = q.order_by(s.c.sent_at.desc(), s.c.id).offset(params.offset).limit(params.limit)
    return [_sent_row(ctx, r, receipts=False) for r in ctx.conn.execute(q)]


@module.query(contract.sent, permission=PERM_READ, projections=_PROJECTIONS)
def sent(ctx: QueryCtx, params: contract.IdParams) -> SentRow:
    """One of the caller's sent messages, with each recipient's delivered and first read times."""
    s = sent_messages
    row = ctx.conn.execute(select(s).where(s.c.id == params.id, s.c.sender == _member_id(ctx))).first()
    if row is None:
        raise AggregateNotFound(params.id)
    return _sent_row(ctx, row, receipts=True)


def _unread(ctx: QueryCtx) -> Any:
    d = deliveries
    return and_(d.c.recipient == _member_id(ctx), d.c.read.is_(False), d.c.archived.is_(False))


@module.query(contract.unread_counts, permission=PERM_READ, projections=_PROJECTIONS)
def unread_counts(ctx: QueryCtx, params: NoParams) -> UnreadCounts:
    d = deliveries
    rows = ctx.conn.execute(select(d.c.category, func.count()).where(_unread(ctx)).group_by(d.c.category)).all()
    by_category = {str(c): int(n) for c, n in rows}
    return UnreadCounts(total=sum(by_category.values()), by_category=by_category)


@module.query(contract.categories, permission=PERM_READ, projections=_PROJECTIONS)
def categories(ctx: QueryCtx, params: NoParams) -> list[str]:
    d = deliveries
    q = select(d.c.category).where(d.c.recipient == _member_id(ctx), d.c.category != "").distinct()
    return sorted(ctx.conn.execute(q).scalars(), key=str.lower)


def _attention(ctx: QueryCtx) -> int:
    """Unread messages, not archived (the desktop badge)."""
    member = ctx.member_id
    if member is None:
        return 0
    d = deliveries
    q = select(func.count()).where(d.c.recipient == member, d.c.read.is_(False), d.c.archived.is_(False))
    return int(ctx.conn.execute(q).scalar_one())


module.attention = _attention
