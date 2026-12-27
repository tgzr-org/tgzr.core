"""The talky module's contract (V3-D10, V3-D76, talky.md): events, models and typed handles.

A **conversation** belongs to one entity (at most one per entity) and is created by its first
message. Each **message** is its own aggregate and its own data subject (``talky-message:<id>``):
deleting it, pruning its conversation or reaching the org's retention age erases its key, so its
body, mentions and attachments can no longer be read. Imports only pydantic and
``tgzr.orgs.contract``::

    from tgzr.orgs.modules.talky import contract as talky

    info = session.query(talky.conversation_for, {"entity_id": shot_id})
    session.command(talky.post, talky.PostMessage(entity_id=shot_id, body="Looks good @[Ann](member:42)"))
    rows = session.query(talky.timeline, {"entity_id": info.entity_id})
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field
from tgzr.orgs.contract import CommandRef, DomainEvent, NoParams, NoPayload, OrgRelationRef, QueryRef, SettingsKeyRef

__all__ = [
    "ATTACHMENTS_PURPOSE",
    "MAX_ATTACHMENTS",
    "MENTION_RE",
    "NAMESPACE",
    "NotifyLevel",
    "PERM_CREATE",
    "PERM_SYSTEM",
    "PERM_HERE",
    "PERM_MODERATE",
    "PERM_POST",
    "PERM_READ",
    "TERMS",
    "TYPING_TOPIC",
    "Attachment",
    "AutoFollow",
    "AttachmentsSettings",
    "ConversationFollowed",
    "ConversationInfo",
    "ConversationPruned",
    "ConversationRow",
    "ConversationStarted",
    "ConversationUnfollowed",
    "EditMessage",
    "EntityParams",
    "Expire",
    "Follow",
    "IdParams",
    "MarkRead",
    "MentionCheck",
    "MentionRow",
    "MentionWarning",
    "MessageDeleted",
    "MessageEdited",
    "MessageExpired",
    "MessagePosted",
    "MessageReacted",
    "MessageRow",
    "MessageUnreacted",
    "PostMessage",
    "Prune",
    "React",
    "ReadMarkerAdvanced",
    "ReadMarkerRead",
    "ReplyPreview",
    "RetentionSettings",
    "TimelineParams",
    "attachments_key",
    "auto_follow",
    "check_mentions",
    "conversation_for",
    "conversations",
    "delete",
    "edit",
    "expire",
    "follow",
    "mark_read",
    "mention_tokens",
    "mentions",
    "message",
    "post",
    "prune",
    "react",
    "retention_key",
    "timeline",
    "unfollow",
    "unreact",
]

NAMESPACE = "talky"
PERM_READ = "talky:read"  # read an entity's conversation (entity viewers)
PERM_POST = "talky:post"  # post, react, follow (entity contributors)
PERM_CREATE = "talky:create"  # start an entity's conversation with its first message (contributors)
PERM_HERE = "talky:here"  # mention @here: every follower (contributors)
PERM_MODERATE = "talky:moderate"  # delete others' messages, prune a conversation (entity managers)
PERM_SYSTEM = "talky:system"  # the module itself: retention, prune, auto-follow (its reactions)

# V3-D84: talky:admin reads the raw events of every member's read markers.
MANAGER = OrgRelationRef(
    NAMESPACE,
    "manager",
    title="Talky managers",
    description="Read every member's read markers (talky:admin).",
)

TYPING_TOPIC = "talky.typing"  # live topic (V3-D77) on entity:<id>: {"typing": true}
ATTACHMENTS_PURPOSE = "talky.attachments"  # blob purpose (V3-D79) on entity:<id>
TERMS = "uploaded_images"  # terms a member agrees to before attaching (V3-D78)
MAX_ATTACHMENTS = 10

NotifyLevel = Literal["all", "mentions", "none"]

# The mention tokens of tgzr.libs.nice's MentionInput (V3-D45), plus @here.
MENTION_RE = re.compile(r"@\[[^\]]*\]\((member|group):([^)\s]+)\)|#\[[^\]]*\]\(entity:([^)\s]+)\)|(?<![\w@])@here\b")


def mention_tokens(body: str) -> list[str]:
    """The mentions of a body, in order and once each: ``member:<id>``, ``group:<name>``,
    ``entity:<id>`` and ``here``."""
    out: list[str] = []
    for m in MENTION_RE.finditer(body):
        if m.group(1):
            token = f"{m.group(1)}:{m.group(2)}"
        elif m.group(3):
            token = f"entity:{m.group(3)}"
        else:
            token = "here"
        if token not in out:
            out.append(token)
    return out


# -- settings (V3-D49) ------------------------------------------------------------------------


class RetentionSettings(BaseModel):
    """How long messages are kept. Read on the org root only: one age for the whole org."""

    retention_days: int = Field(default=183, ge=1, le=3650, description="Messages older than this are erased")


class AttachmentsSettings(BaseModel):
    """Whether messages may carry images, cascading down the entity tree. Changing it affects
    only future messages."""

    enabled: bool = Field(
        default=True,
        description="Members may attach images (after agreeing to the terms); needs the org to store files (a blob store)",
    )


retention_key = SettingsKeyRef[RetentionSettings]("talky.retention")
attachments_key = SettingsKeyRef[AttachmentsSettings]("talky.attachments")


# -- events -----------------------------------------------------------------------------------


class Attachment(BaseModel):
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    content_type: str = Field(max_length=100)
    size: int = Field(ge=0)
    name: str = Field(default="", max_length=200)


class MessagePosted(DomainEvent):
    """A message in an entity's conversation (stream ``talky.Message``)."""

    TOPIC = "talky.Message.Posted"
    PERSONAL_FIELDS = ("body", "mentions", "attachments")
    DATA_SUBJECT = "data_subject"
    data_subject: str  # talky-message:<id>: erased with the message
    entity_id: str  # the conversation's entity
    author: str  # member id
    body: str
    mentions: list[str] = Field(default_factory=list)  # mention_tokens(body)
    attachments: list[Attachment] = Field(default_factory=list)
    notified: list[str] = Field(default_factory=list)  # member ids a mention notifies (they may read it)
    reply_to: str | None = None
    thread_root: str | None = None
    asked_entity_id: str | None = None  # the descendant the author was asked about (the #chip)


class MessageEdited(DomainEvent):
    TOPIC = "talky.Message.Edited"
    PERSONAL_FIELDS = ("body", "mentions")
    DATA_SUBJECT = "data_subject"
    data_subject: str
    body: str
    mentions: list[str] = Field(default_factory=list)
    notified: list[str] = Field(default_factory=list)  # newly mentioned members only


class MessageDeleted(DomainEvent):
    """Deleted by its author or a moderator: its key is erased."""

    TOPIC = "talky.Message.Deleted"
    by: str


class MessageExpired(DomainEvent):
    """Erased by retention or a prune: its key is erased and it disappears."""

    TOPIC = "talky.Message.Expired"
    reason: Literal["retention", "prune"]


class MessageReacted(DomainEvent):
    TOPIC = "talky.Message.Reacted"
    member: str
    emoji: str


class MessageUnreacted(DomainEvent):
    TOPIC = "talky.Message.Unreacted"
    member: str
    emoji: str


class ConversationStarted(DomainEvent):
    """An entity's conversation, started by the reaction to its first message (stream ``talky.Conversation``)."""

    TOPIC = "talky.Conversation.Started"
    entity_id: str


class ConversationFollowed(DomainEvent):
    """A member follows an entity's conversation, at a notification level."""

    TOPIC = "talky.Conversation.Followed"
    entity_id: str
    member: str
    level: NotifyLevel = "mentions"


class ConversationUnfollowed(DomainEvent):
    TOPIC = "talky.Conversation.Unfollowed"
    entity_id: str
    member: str


class ConversationPruned(DomainEvent):
    """A moderator erases every message posted before ``before``."""

    TOPIC = "talky.Conversation.Pruned"
    entity_id: str
    before: datetime
    by: str


class ReadMarkerRead(DomainEvent):
    """How far a member has read an entity's conversation (stream ``talky.ReadMarker``)."""

    TOPIC = "talky.ReadMarker.Read"
    member: str
    entity_id: str
    read_until: datetime  # the newest message's posting time the member saw


class ReadMarkerAdvanced(DomainEvent):
    """A member read further."""

    TOPIC = "talky.ReadMarker.Advanced"
    member: str
    entity_id: str
    read_until: datetime


# -- commands ---------------------------------------------------------------------------------

_ID = Field(min_length=1, max_length=64)


class PostMessage(BaseModel):
    entity_id: str = _ID
    body: str = Field(default="", max_length=20_000, description="Markdown with mention tokens")
    attachments: list[Attachment] = Field(default_factory=list, max_length=MAX_ATTACHMENTS)
    reply_to: str | None = Field(default=None, max_length=64)
    thread_root: str | None = Field(default=None, max_length=64, description="Post in this message's thread")
    asked_entity_id: str | None = Field(
        default=None,
        max_length=64,
        description="The entity the member asked about, when the conversation is an ancestor's",
    )


class EditMessage(BaseModel):
    body: str = Field(min_length=1, max_length=20_000)


class React(BaseModel):
    emoji: str = Field(min_length=1, max_length=32)


class Expire(BaseModel):
    reason: Literal["retention", "prune"]


class AutoFollow(BaseModel):
    """The module's reaction: members who posted or were mentioned follow the conversation."""

    entity_id: str = _ID
    posters: list[str] = Field(default_factory=list)  # follow again even after unfollowing
    mentioned: list[str] = Field(default_factory=list)  # follow unless they unfollowed


class Follow(BaseModel):
    entity_id: str = _ID
    level: NotifyLevel = "mentions"


class EntityParams(BaseModel):
    entity_id: str = _ID


class Prune(BaseModel):
    entity_id: str = _ID
    before: datetime


class MarkRead(BaseModel):
    entity_id: str = _ID
    read_until: datetime


post = CommandRef[PostMessage]("talky.Message.post", creates=True)
edit = CommandRef[EditMessage]("talky.Message.edit")
delete = CommandRef[NoPayload]("talky.Message.delete")
react = CommandRef[React]("talky.Message.react")
unreact = CommandRef[React]("talky.Message.unreact")
expire = CommandRef[Expire]("talky.Message.expire")
follow = CommandRef[Follow]("talky.Conversation.follow", creates=True)
auto_follow = CommandRef[AutoFollow]("talky.Conversation.auto_follow", creates=True)
unfollow = CommandRef[EntityParams]("talky.Conversation.unfollow", creates=True)
prune = CommandRef[Prune]("talky.Conversation.prune", creates=True)
mark_read = CommandRef[MarkRead]("talky.ReadMarker.mark_read", creates=True)


# -- queries ----------------------------------------------------------------------------------


class ConversationInfo(BaseModel):
    """What the panel shows when a member asks about an entity."""

    asked_entity_id: str
    asked_entity_name: str = ""
    entity_id: str | None  # where the conversation shown lives: the entity, a visible ancestor, or None
    entity_name: str = ""  # the conversation's entity's name
    entity_type: str = ""  # the title of its type, for people ("Shot")
    entity_icon: str = ""
    exists: bool  # the asked entity has its own conversation
    is_ancestor: bool  # the conversation shown is an ancestor's
    can_post: bool  # in the conversation shown (or the asked entity when there is none)
    can_create: bool  # may start the asked entity's own conversation
    can_moderate: bool
    can_mention_here: bool
    attachments_enabled: bool  # talky.attachments on the conversation's entity
    max_image_bytes: int  # the org's largest file (MAX_BLOB_BYTES)
    retention_days: int
    level: NotifyLevel | None  # the caller's level, None when not following
    followers: int
    unread: int
    read_until: datetime | None = None  # the caller's read marker in the conversation shown
    me: str | None = None  # the caller's member id (their own messages)


class TimelineParams(BaseModel):
    entity_id: str = _ID
    before: datetime | None = Field(default=None, description="Older than this (paging back)")
    limit: int = Field(default=50, ge=1, le=200)
    thread_root: str | None = Field(default=None, description="A thread's replies instead of the main timeline")


class IdParams(BaseModel):
    id: str = _ID


class ReplyPreview(BaseModel):
    id: str
    author: str
    author_name: str
    excerpt: str | None  # None when erased or deleted


class MessageRow(BaseModel):
    id: str
    entity_id: str
    author: str
    author_name: str
    body: str | None  # None once deleted (a tombstone)
    mentions: list[str]
    attachments: list[Attachment]
    reply_to: ReplyPreview | None
    thread_root: str | None
    thread_count: int  # replies in this message's thread
    last_thread_at: datetime | None
    reactions: dict[str, list[str]]  # emoji -> member ids
    asked_entity_id: str | None
    posted_at: datetime
    edited_at: datetime | None
    deleted: bool


class ConversationRow(BaseModel):
    entity_id: str
    entity_name: str
    entity_type: str = Field(default="", description="The entity's type: its title, for people ('Shot')")
    entity_icon: str = Field(default="", description="The icon of its type")
    last_message_at: datetime | None
    unread: int
    unread_mentions: int
    level: NotifyLevel | None  # None: not following (listed for a mention)


class MentionRow(BaseModel):
    message: MessageRow
    entity_name: str
    unread: bool


class MentionCheck(BaseModel):
    entity_id: str = _ID
    body: str = Field(max_length=20_000)


class MentionWarning(BaseModel):
    token: str
    reason: str  # "cannot read this conversation", "@here needs talky:here"...


conversation_for = QueryRef[EntityParams, ConversationInfo]("talky.conversation_for")
timeline = QueryRef[TimelineParams, list[MessageRow]]("talky.timeline")
message = QueryRef[IdParams, MessageRow]("talky.message")
conversations = QueryRef[NoParams, list[ConversationRow]]("talky.conversations")
mentions = QueryRef[NoParams, list[MentionRow]]("talky.mentions")
check_mentions = QueryRef[MentionCheck, list[MentionWarning]]("talky.check_mentions")
