"""The messages module's contract (V3-D10, V3-D45): events, models and typed handles.

A **message** is sent once (``messages.Message``: the sender's copy) and **delivered** to each
recipient (``messages.Delivery``: their own copy, with their read state, category and archived
flag). Recipients are members and groups (a group is fanned out when sent). The sender sees, per
recipient, when it was delivered and first read; never the recipient's other changes. Imports
only pydantic and ``tgzr.orgs.contract``::

    from tgzr.orgs.modules.messages import contract as messages

    session.command(messages.send, messages.SendMessage(to=["member:42", "group:layout"], subject="Hi", body="..."))
    rows = session.query(messages.inbox, messages.InboxParams(filter=messages.MessageFilter(unread_only=True)))
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator
from tgzr.orgs.contract import CommandRef, DomainEvent, NoParams, NoPayload, OrgRelationRef, QueryRef

__all__ = [
    "NAMESPACE",
    "PERM_DELIVER",
    "PERM_READ",
    "PERM_SEND",
    "PERM_SEND_UI",
    "Deliver",
    "DeliveryArchived",
    "DeliveryCategorized",
    "DeliveryDelivered",
    "DeliveryRead",
    "DeliveryUnarchived",
    "DeliveryUnread",
    "IdParams",
    "MessageSent",
    "deliver",
    "BodyFormat",
    "DeliveryRow",
    "InboxParams",
    "MessageFilter",
    "OutboxParams",
    "Receipt",
    "SendMessage",
    "SentRow",
    "SetCategory",
    "UnreadCounts",
    "archive",
    "categories",
    "delivery",
    "inbox",
    "mark_read",
    "mark_unread",
    "outbox",
    "send",
    "sent",
    "set_category",
    "unarchive",
    "unread_counts",
]

NAMESPACE = "messages"
PERM_READ = "messages:read"  # members: their own mailboxes, and filing what they received
PERM_SEND = "messages:send"  # members: plain (markdown) messages
PERM_SEND_UI = "messages:send_ui"  # apps and services: remote UI bodies (actions confirmed by the reader)
PERM_DELIVER = "messages:deliver"  # the module itself (its reaction fans a message out)

# Org relations (V3-D84): org:self#messages:ui_sender@service:<client id> lets an app or a
# service send remote UI bodies; messages:manager reads every message's raw events
# (messages:admin), so it reads everyone's mail: grant it with care.
UI_SENDER = OrgRelationRef(
    NAMESPACE,
    "ui_sender",
    title="Remote UI senders",
    description="Send messages with a remote UI body (actions the reader confirms).",
)
MANAGER = OrgRelationRef(
    NAMESPACE,
    "manager",
    title="Message managers",
    description="Read every message's events (messages:admin): everyone's mail.",
)

BodyFormat = Literal["text", "remote_ui"]
RECIPIENT_PATTERN = r"^(member:[A-Za-z0-9-]{1,64}|group:[A-Za-z0-9][A-Za-z0-9_.-]{0,99})$"

# -- events --------------------------------------------------------------------------------


class MessageSent(DomainEvent):
    """The sender's copy (stream ``messages.Message``)."""

    TOPIC = "messages.Message.Sent"
    PERSONAL_FIELDS = ("subject", "body")
    DATA_SUBJECT = "sender"
    sender: str  # the member id, or "service:<id>"
    sender_label: str = ""  # a service's or an app's name (a member's comes from the member book)
    to: list[str]  # as given: "member:<id>", "group:<name>"
    recipients: list[str]  # the member ids it was delivered to (groups expanded when sent)
    subject: str
    body: str
    body_format: BodyFormat = "text"
    tags: list[str] = Field(default_factory=list)
    entity_id: str | None = None
    in_reply_to: str | None = None


class DeliveryDelivered(DomainEvent):
    """A recipient's copy (stream ``messages.Delivery``); its content is theirs."""

    TOPIC = "messages.Delivery.Delivered"
    PERSONAL_FIELDS = ("subject", "body")
    DATA_SUBJECT = "recipient"
    recipient: str  # the member id
    message_id: str
    sender: str
    sender_label: str = ""
    subject: str
    body: str
    body_format: BodyFormat = "text"
    tags: list[str] = Field(default_factory=list)
    entity_id: str | None = None
    in_reply_to: str | None = None


class DeliveryRead(DomainEvent):
    TOPIC = "messages.Delivery.Read"


class DeliveryUnread(DomainEvent):
    TOPIC = "messages.Delivery.Unread"


class DeliveryCategorized(DomainEvent):
    TOPIC = "messages.Delivery.Categorized"
    category: str  # "" : none


class DeliveryArchived(DomainEvent):
    TOPIC = "messages.Delivery.Archived"


class DeliveryUnarchived(DomainEvent):
    TOPIC = "messages.Delivery.Unarchived"


# -- commands --------------------------------------------------------------------------------


class SendMessage(BaseModel):
    to: list[str] = Field(min_length=1, max_length=200, description="member:<id> and group:<name>")
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(default="", max_length=100_000)
    body_format: BodyFormat = "text"
    tags: list[str] = Field(default_factory=list, max_length=20)
    entity_id: str | None = None
    in_reply_to: str | None = None
    sender_label: str = Field(default="", max_length=100, description="A service's or an app's name")

    @field_validator("to")
    @classmethod
    def _recipients(cls, value: list[str]) -> list[str]:
        import re

        bad = [v for v in value if not re.match(RECIPIENT_PATTERN, v)]
        if bad:
            raise ValueError(f"recipients are member:<id> or group:<name>: {bad}")
        return list(dict.fromkeys(value))

    @field_validator("tags")
    @classmethod
    def _tags(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(t.strip() for t in value if t.strip()))


class Deliver(BaseModel):  # the module's reaction only (PERM_DELIVER)
    message_id: str
    recipient: str


class SetCategory(BaseModel):
    category: str = Field(default="", max_length=60)


send = CommandRef[SendMessage]("messages.Message.send", creates=True)
deliver = CommandRef[Deliver]("messages.Delivery.deliver", creates=True)
mark_read = CommandRef[NoPayload]("messages.Delivery.mark_read")
mark_unread = CommandRef[NoPayload]("messages.Delivery.mark_unread")
set_category = CommandRef[SetCategory]("messages.Delivery.set_category")
archive = CommandRef[NoPayload]("messages.Delivery.archive")
unarchive = CommandRef[NoPayload]("messages.Delivery.unarchive")

# -- queries ---------------------------------------------------------------------------------


class MessageFilter(BaseModel):
    """What to list: the inbox and outbox queries, the search box and dialog, the mini inbox
    and the widget all use it. Text fields match case-insensitively, anywhere."""

    text: str = Field(default="", max_length=200, description="In the sender, the subject or the body")
    from_: str = Field(default="", alias="from", max_length=200, description="The sender's name")
    subject: str = Field(default="", max_length=200)
    body: str = Field(default="", max_length=200)
    tags: list[str] = Field(default_factory=list, description="Every one of these tags")
    category: str | None = Field(default=None, description="This category ('' : none); None: any")
    unread_only: bool = False
    include_archived: bool = False
    entity_id: str | None = None

    model_config = {"populate_by_name": True}


class InboxParams(BaseModel):
    filter: MessageFilter = Field(default_factory=MessageFilter)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=500)


class OutboxParams(BaseModel):
    filter: MessageFilter = Field(default_factory=MessageFilter)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=500)


class DeliveryRow(BaseModel):
    id: str  # the delivery's id (commands on it)
    message_id: str
    sender: str
    sender_name: str
    subject: str | None  # None once erased
    body: str | None
    body_format: BodyFormat
    tags: list[str]
    entity_id: str | None
    in_reply_to: str | None
    sent_at: datetime
    read: bool
    first_read_at: datetime | None
    category: str
    archived: bool


class Receipt(BaseModel):
    recipient: str  # the member id
    name: str
    delivered_at: datetime
    first_read_at: datetime | None


class SentRow(BaseModel):
    id: str  # the message's id
    to: list[str]
    to_names: list[str]
    subject: str | None
    body: str | None
    body_format: BodyFormat
    tags: list[str]
    entity_id: str | None
    in_reply_to: str | None
    sent_at: datetime
    receipts: list[Receipt] = Field(default_factory=list)  # filled by `sent(id)`, empty in lists


class IdParams(BaseModel):
    id: str


class UnreadCounts(BaseModel):
    total: int
    by_category: dict[str, int]  # category ("" : none) -> unread, not archived


inbox = QueryRef[InboxParams, list[DeliveryRow]]("messages.inbox")
outbox = QueryRef[OutboxParams, list[SentRow]]("messages.outbox")
delivery = QueryRef[IdParams, DeliveryRow]("messages.delivery")
sent = QueryRef[IdParams, SentRow]("messages.sent")
unread_counts = QueryRef[NoParams, UnreadCounts]("messages.unread_counts")
categories = QueryRef[NoParams, list[str]]("messages.categories")
