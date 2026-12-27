"""talky, org side (needs ``tgzr.orgs.modules.talky[org]``), V3-D76, V3-D79, talky.md.

* ``talky.Message`` is one message: its own data subject (``talky-message:<id>``), its body,
  mentions and attachments encrypted for it. Deleting, pruning and retention erase its key.
  Its events are readable by whoever may read the conversation (``entity:<id>``).
* ``talky.Conversation`` (one per entity, id from the entity) holds the followers, their
  notification level and ``prune_before``; the reaction to a first message starts it.
* ``talky.ReadMarker`` (one per member and entity) says how far a member has read.
* The ``talky.conversations`` projection holds the timeline, threads, reactions, mentions,
  followers and read markers. Queries hide messages past the retention age or a prune at once;
  the module's reactions erase them (lazily: when a message is posted, no scheduler).
* ``attention`` (the desktop badge): unread mentions.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    MetaData,
    String,
    Table,
    Text,
    and_,
    delete,
    func,
    insert,
    or_,
    select,
    update,
)
from tgzr.orgs.contract import NoParams
from tgzr.orgs.eventstore import AggregateNotFound, EventFilter
from tgzr.orgs.org.modules import (
    BlobPurpose,
    CommandCtx,
    CommandRejected,
    EdgeInfo,
    LiveTopic,
    Module,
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
    ATTACHMENTS_PURPOSE,
    PERM_CREATE,
    PERM_HERE,
    PERM_MODERATE,
    PERM_POST,
    PERM_READ,
    PERM_SYSTEM,
    TERMS,
    Attachment,
    ConversationInfo,
    ConversationRow,
    MentionRow,
    MentionWarning,
    MessageRow,
    ReplyPreview,
    mention_tokens,
)

NICE_CLIENT = "tgzr.edge.nice_client"
APP = "tgzr.edge.nice_apps.talky"
_ID_NAMESPACE = uuid.UUID("3f6c1e52-8a0d-4b7e-9c21-5d4e7a9b0c18")
DELETED_USER = "deleted user"  # shown for an author the org no longer knows
PURGE_BATCH = 200  # messages expired per reaction run; the next post continues


def edge_requirements(edge: EdgeInfo) -> list[str]:
    """Every member's client gets the Talky app, at the client's own version (V3-D3)."""
    if edge.client_name != NICE_CLIENT:
        return []
    return [f"{APP}=={edge.client_version}"]


module = Module(
    namespace=contract.NAMESPACE,
    version=__version__,  # the lockstep version (V3-D3)
    publisher="platform",
    org_api=">=3,<4",
    requires=("entities", "terms"),
    description="Conversations about entities: messages, mentions, reactions, replies and threads",
    migrations=Path(__file__).parent / "migrations",
    org_relations=[contract.MANAGER],
    permissions={
        # Members list their own conversations and mentions (org:self); each conversation
        # follows its entity's access.
        PERM_READ: {"entity": "viewer", "org": "member"},
        PERM_POST: {"entity": "contributor"},
        PERM_CREATE: {"entity": "contributor"},
        PERM_HERE: {"entity": "contributor"},
        PERM_MODERATE: {"entity": "manager"},
        "talky:admin": {"org": ["admin", contract.MANAGER.relation]},
    },
    settings=[
        SettingsKey(
            contract.retention_key,
            title="Talky retention",
            description="Messages older than this are erased (read on the org root only)",
            read=PERM_READ,
            levels="top_level",
        ),
        SettingsKey(
            contract.attachments_key,
            title="Talky attachments",
            description="Whether messages in this entity's conversation may carry images (future messages only)",
            read=PERM_READ,
        ),
    ],
    live_topics={"typing": LiveTopic(read=PERM_READ, publish=PERM_POST)},
    blob_purposes={"attachments": BlobPurpose(write=PERM_POST, read=PERM_READ)},
    edge_requirements=edge_requirements,
)


def _entity(entity_id: str) -> str:
    return f"entity:{entity_id}"


def conversation_id(entity_id: str) -> uuid.UUID:
    return uuid.uuid5(_ID_NAMESPACE, f"conversation/{entity_id}")


def read_marker_id(member: str, entity_id: str) -> uuid.UUID:
    return uuid.uuid5(_ID_NAMESPACE, f"read/{member}/{entity_id}")


def _utc(when: datetime) -> datetime:
    """SQLite gives the times back without their zone: they are UTC."""
    return when.replace(tzinfo=UTC) if when.tzinfo is None else when.astimezone(UTC)


def _maybe_utc(when: datetime | None) -> datetime | None:
    return None if when is None else _utc(when)


# -- aggregates ---------------------------------------------------------------------------


class Message(OrgAggregate):
    TOPIC = "talky.Message"

    Posted = contract.MessagePosted
    Edited = contract.MessageEdited
    Deleted = contract.MessageDeleted
    Expired = contract.MessageExpired
    Reacted = contract.MessageReacted
    Unreacted = contract.MessageUnreacted

    @staticmethod
    def create_id(data_subject: str) -> str:
        return data_subject.split(":", 1)[1]

    def access_object(self) -> str:
        return _entity(self.entity_id)

    @event(Posted)
    def __init__(
        self,
        data_subject: str,
        entity_id: str,
        author: str,
        body: str,
        mentions: list[str] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        notified: list[str] | None = None,
        reply_to: str | None = None,
        thread_root: str | None = None,
        asked_entity_id: str | None = None,
    ) -> None:
        self.data_subject = data_subject
        self.entity_id, self.author = entity_id, author
        self.body = body
        self.attachments = [Attachment.model_validate(a) for a in attachments or []]
        self.notified = set(notified or [])
        self.reply_to, self.thread_root = reply_to, thread_root
        self.deleted = False
        self.expired = False
        self.reactions: set[tuple[str, str]] = set()

    @event(Edited)
    def _edit(self, data_subject: str, body: str, mentions: list[str], notified: list[str]) -> None:
        self.body = body
        self.notified |= set(notified)

    @event(Deleted)
    def _delete(self, by: str) -> None:
        self.deleted = True

    @event(Expired)
    def _expire(self, reason: str) -> None:
        self.expired = True

    @event(Reacted)
    def _react(self, member: str, emoji: str) -> None:
        self.reactions.add((member, emoji))

    @event(Unreacted)
    def _unreact(self, member: str, emoji: str) -> None:
        self.reactions.discard((member, emoji))


class Conversation(OrgAggregate):
    TOPIC = "talky.Conversation"

    Started = contract.ConversationStarted
    Followed = contract.ConversationFollowed
    Unfollowed = contract.ConversationUnfollowed
    Pruned = contract.ConversationPruned

    @staticmethod
    def create_id(entity_id: str) -> uuid.UUID:
        return conversation_id(entity_id)

    def access_object(self) -> str:
        return _entity(self.entity_id)

    @event(Started)
    def __init__(self, entity_id: str) -> None:
        self.entity_id = entity_id
        self.followers: dict[str, str] = {}
        self.unfollowed: set[str] = set()
        self.prune_before: datetime | None = None

    @event(Followed)
    def _follow(self, entity_id: str, member: str, level: str) -> None:
        self.followers[member] = level
        self.unfollowed.discard(member)

    @event(Unfollowed)
    def _unfollow(self, entity_id: str, member: str) -> None:
        self.followers.pop(member, None)
        self.unfollowed.add(member)

    @event(Pruned)
    def _prune(self, entity_id: str, before: datetime, by: str) -> None:
        self.prune_before = _utc(before) if isinstance(before, datetime) else _utc(datetime.fromisoformat(before))


class ReadMarker(OrgAggregate):
    TOPIC = "talky.ReadMarker"
    OWNER_READABLE = True

    Read = contract.ReadMarkerRead
    Advanced = contract.ReadMarkerAdvanced

    @staticmethod
    def create_id(member: str, entity_id: str) -> uuid.UUID:
        return read_marker_id(member, entity_id)

    def access_object(self) -> str:
        return f"user:{self.member}"

    @event(Read)
    def __init__(self, member: str, entity_id: str, read_until: datetime) -> None:
        self.member, self.entity_id = member, entity_id
        self.read_until = _when(read_until)

    @event(Advanced)
    def _read(self, member: str, entity_id: str, read_until: datetime) -> None:
        self.read_until = _when(read_until)


def _when(value: datetime | str) -> datetime:
    return _utc(value if isinstance(value, datetime) else datetime.fromisoformat(value))


module.aggregate(Message, read_permission=PERM_READ)
module.aggregate(Conversation, read_permission=PERM_READ)
module.aggregate(ReadMarker, read_permission="talky:admin")


# -- helpers ----------------------------------------------------------------------------------


def _member_id(ctx: CommandCtx | QueryCtx) -> str:
    member = ctx.member_id
    if member is None:
        raise CommandRejected("talky is for org members, and this caller is not one")
    return member


def _on_payload_entity(ctx: Any, payload: Any, aggregate_id: str | None) -> str:
    return _entity(payload.entity_id)


def _on_message(ctx: Any, payload: Any, aggregate_id: str | None) -> str:
    """A message's entity, from its first event (never a lagging projection)."""
    if ctx is None or aggregate_id is None:
        return "org:self"
    found = ctx.module.read_events(
        after=0, limit=1, filter=EventFilter.of(stream_ids=[aggregate_id], event_types=["talky.Message.Posted"])
    )
    return found[0].access_object if found else "org:self"


def _load_conversation(ctx: CommandCtx, entity_id: str) -> Conversation | None:
    try:
        return ctx.load(Conversation, str(conversation_id(entity_id)))
    except AggregateNotFound:
        return None


def _load_message(ctx: CommandCtx | ReactionCtx, message_id: str) -> Message:
    msg = ctx.load(Message, message_id)
    if msg.expired:
        raise AggregateNotFound(message_id)
    return msg


def _live_entity(conn: Any, entity_id: str) -> Any:
    from tgzr.orgs.org.builtin.entities import tree

    row = conn.execute(select(tree.c.id, tree.c.archived).where(tree.c.id == entity_id)).first()
    if row is None:
        raise CommandRejected(f"no entity {entity_id}", reason="unknown_entity")
    return row


def _is_descendant(conn: Any, ancestor_id: str, descendant_id: str) -> bool:
    from tgzr.orgs.org.builtin.entities import ancestors as a

    q = select(a.c.depth).where(a.c.ancestor_id == ancestor_id, a.c.descendant_id == descendant_id)
    return conn.execute(q).first() is not None


def _retention_days(ctx: Any, conn: Any = None) -> int:
    return int(ctx.module.settings(contract.retention_key, None, conn=conn).retention_days)


def _cutoff(ctx: Any, conn: Any = None) -> datetime:
    return datetime.now(UTC) - timedelta(days=_retention_days(ctx, conn))


def _attachments_enabled(ctx: Any, entity_id: str, conn: Any = None) -> bool:
    """Images need the setting on and an org that stores files (a blob store)."""
    if not ctx.module.blobs_enabled:
        return False
    return bool(ctx.module.settings(contract.attachments_key, entity_id, conn=conn).enabled)


def _resolve_mentions(
    ctx: CommandCtx | QueryCtx,
    entity_id: str,
    tokens: list[str],
    author: str,
    conversation: Conversation | None,
) -> tuple[list[str], list[MentionWarning]]:
    """(members a body's mentions notify, warnings for the author). A mentioned member or group
    member is notified only when they may read the conversation and do not mute it; ``here``
    means the followers (V3-D76)."""
    obj = _entity(entity_id)
    followers = conversation.followers if conversation is not None else {}
    notified: list[str] = []
    warnings: list[MentionWarning] = []

    def add(member: str) -> None:
        if member != author and member not in notified and followers.get(member) != "none":
            notified.append(member)

    for token in tokens:
        kind, _, value = token.partition(":")
        if kind == "member":
            if not ctx.module.member_allows(value, PERM_READ, obj):
                warnings.append(MentionWarning(token=token, reason="cannot read this conversation"))
                continue
            add(value)
        elif kind == "group":
            members = ctx.module.group_members(value)
            readers = {m for m in members if ctx.module.member_allows(m, PERM_READ, obj)}
            if len(readers) < len(members):
                missing = len(members) - len(readers)
                warnings.append(
                    MentionWarning(token=token, reason=f"{missing} of its members cannot read this conversation")
                )
            for m in sorted(readers):
                add(m)
        elif kind == "here":
            if not ctx.module.allows(ctx.principal, PERM_HERE, obj):
                warnings.append(MentionWarning(token=token, reason=f"@here needs {PERM_HERE}"))
                continue
            for m, level in sorted(followers.items()):
                if level != "none" and ctx.module.member_allows(m, PERM_READ, obj):
                    add(m)
    return notified, warnings


# -- commands ---------------------------------------------------------------------------------


@module.command(contract.post, aggregate=Message, permission=PERM_POST, on=_on_payload_entity)
def post(ctx: CommandCtx, payload: contract.PostMessage) -> Message:
    """Post in an entity's conversation; the first message starts it (``talky:create``)."""
    author = _member_id(ctx)
    entity_id = payload.entity_id
    obj = _entity(entity_id)
    if not payload.body.strip() and not payload.attachments:
        raise CommandRejected("a message needs a text or an image")
    with ctx.module.read_connection() as conn:
        if _live_entity(conn, entity_id).archived:
            raise CommandRejected(f"entity {entity_id} is archived", reason="archived_entity")
        if payload.asked_entity_id and not _is_descendant(conn, entity_id, payload.asked_entity_id):
            raise CommandRejected(f"{payload.asked_entity_id} is not under {entity_id}")
        attachments_enabled = _attachments_enabled(ctx, entity_id, conn)
    conversation = _load_conversation(ctx, entity_id)
    if conversation is None and not ctx.module.allows(ctx.principal, PERM_CREATE, obj):
        raise CommandRejected(f"starting this conversation needs {PERM_CREATE}", reason="permission_denied")
    for ref, what in ((payload.reply_to, "reply_to"), (payload.thread_root, "thread_root")):
        if ref is None:
            continue
        try:
            other = _load_message(ctx, ref)
        except AggregateNotFound:
            raise CommandRejected(f"{what}: no message {ref}") from None
        if other.entity_id != entity_id:
            raise CommandRejected(f"{what}: message {ref} is in another conversation")
        if what == "thread_root" and other.thread_root is not None:
            raise CommandRejected("threads have one level: post in the thread's first message")
    if payload.attachments:
        if not attachments_enabled:
            raise CommandRejected("images are turned off in this conversation", reason="attachments_disabled")
        ctx.require_agreement(TERMS)
        for a in payload.attachments:
            if not ctx.module.blob_linked(a.sha256, ATTACHMENTS_PURPOSE, obj):
                raise CommandRejected(f"image {a.sha256} was not uploaded for this conversation")
    tokens = mention_tokens(payload.body)
    notified, warnings = _resolve_mentions(ctx, entity_id, tokens, author, conversation)
    refused = [w for w in warnings if w.token == "here"]
    if refused:
        raise CommandRejected(refused[0].reason, reason="permission_denied")
    return Message(
        data_subject=f"talky-message:{uuid.uuid4()}",
        entity_id=entity_id,
        author=author,
        body=payload.body,
        mentions=tokens,
        attachments=[a.model_dump() for a in payload.attachments],
        notified=notified,
        reply_to=payload.reply_to,
        thread_root=payload.thread_root,
        asked_entity_id=payload.asked_entity_id,
    )


@module.command(contract.edit, aggregate=Message, permission=PERM_POST, on=_on_message)
def edit(ctx: CommandCtx, msg: Message, payload: contract.EditMessage) -> None:
    if msg.expired or msg.author != _member_id(ctx):
        raise AggregateNotFound(str(msg.id))  # another's message: as if it did not exist
    if msg.deleted:
        raise CommandRejected("this message was deleted")
    if payload.body == msg.body:
        return
    tokens = mention_tokens(payload.body)
    conversation = _load_conversation(ctx, msg.entity_id)
    notified, warnings = _resolve_mentions(ctx, msg.entity_id, tokens, msg.author, conversation)
    if any(w.token == "here" for w in warnings):
        raise CommandRejected(f"@here needs {PERM_HERE}", reason="permission_denied")
    msg._edit(
        data_subject=msg.data_subject,
        body=payload.body,
        mentions=tokens,
        notified=[m for m in notified if m not in msg.notified],
    )


@module.command(contract.delete, aggregate=Message, permission=PERM_READ, on=_on_message)
def delete_message(ctx: CommandCtx, msg: Message, payload: NoPayload) -> None:
    """The author's own message, or anyone's for a moderator; its key is erased."""
    me = _member_id(ctx)
    if msg.expired:
        raise AggregateNotFound(str(msg.id))
    if msg.author != me and not ctx.module.allows(ctx.principal, PERM_MODERATE, _entity(msg.entity_id)):
        raise CommandRejected(f"deleting another member's message needs {PERM_MODERATE}", reason="permission_denied")
    if not msg.deleted:
        msg._delete(by=me)


@module.command(contract.react, aggregate=Message, permission=PERM_POST, on=_on_message)
def react(ctx: CommandCtx, msg: Message, payload: contract.React) -> None:
    me = _member_id(ctx)
    if msg.expired or msg.deleted:
        raise AggregateNotFound(str(msg.id))
    if (me, payload.emoji) not in msg.reactions:
        msg._react(member=me, emoji=payload.emoji)


@module.command(contract.unreact, aggregate=Message, permission=PERM_POST, on=_on_message)
def unreact(ctx: CommandCtx, msg: Message, payload: contract.React) -> None:
    me = _member_id(ctx)
    if (me, payload.emoji) in msg.reactions:
        msg._unreact(member=me, emoji=payload.emoji)


@module.command(contract.expire, aggregate=Message, permission=PERM_SYSTEM)
def expire(ctx: CommandCtx, msg: Message, payload: contract.Expire) -> None:
    """The module's reactions only: retention and prunes."""
    if not msg.expired:
        msg._expire(reason=payload.reason)


@module.command(contract.follow, aggregate=Conversation, permission=PERM_READ, on=_on_payload_entity)
def follow(ctx: CommandCtx, payload: contract.Follow) -> Conversation:
    me = _member_id(ctx)
    conversation = _load_conversation(ctx, payload.entity_id)
    if conversation is None:
        raise CommandRejected("this entity has no conversation yet", reason="no_conversation")
    if conversation.followers.get(me) != payload.level:
        conversation._follow(entity_id=payload.entity_id, member=me, level=payload.level)
    return conversation


@module.command(contract.unfollow, aggregate=Conversation, permission=PERM_READ, on=_on_payload_entity)
def unfollow(ctx: CommandCtx, payload: contract.EntityParams) -> Conversation:
    me = _member_id(ctx)
    conversation = _load_conversation(ctx, payload.entity_id)
    if conversation is None:
        raise CommandRejected("this entity has no conversation yet", reason="no_conversation")
    if me in conversation.followers:
        conversation._unfollow(entity_id=payload.entity_id, member=me)
    return conversation


@module.command(contract.auto_follow, aggregate=Conversation, permission=PERM_SYSTEM)
def auto_follow(ctx: CommandCtx, payload: contract.AutoFollow) -> Conversation:
    """The module's reaction only: starts the conversation, and makes posters and mentioned
    members follow it (a mentioned member who unfollowed stays out)."""
    conversation = _load_conversation(ctx, payload.entity_id) or Conversation(entity_id=payload.entity_id)
    for m in payload.posters:
        if m not in conversation.followers:
            conversation._follow(entity_id=payload.entity_id, member=m, level="mentions")
    for m in payload.mentioned:
        if m not in conversation.followers and m not in conversation.unfollowed:
            conversation._follow(entity_id=payload.entity_id, member=m, level="mentions")
    return conversation


@module.command(contract.prune, aggregate=Conversation, permission=PERM_MODERATE, on=_on_payload_entity)
def prune(ctx: CommandCtx, payload: contract.Prune) -> Conversation:
    """Erase every message posted before a date (the module's reaction expires them)."""
    me = _member_id(ctx)
    conversation = _load_conversation(ctx, payload.entity_id)
    if conversation is None:
        raise CommandRejected("this entity has no conversation yet", reason="no_conversation")
    before = _utc(payload.before)
    if before > datetime.now(UTC):
        raise CommandRejected("a prune date cannot be in the future")
    if conversation.prune_before is None or before > conversation.prune_before:
        conversation._prune(entity_id=payload.entity_id, before=before, by=me)
    return conversation


@module.command(contract.mark_read, aggregate=ReadMarker, permission=PERM_READ, on=_on_payload_entity)
def mark_read(ctx: CommandCtx, payload: contract.MarkRead) -> ReadMarker:
    me = _member_id(ctx)
    until = _utc(payload.read_until)
    try:
        marker = ctx.load(ReadMarker, str(read_marker_id(me, payload.entity_id)))
    except AggregateNotFound:
        return ReadMarker(member=me, entity_id=payload.entity_id, read_until=until)
    if until > marker.read_until:
        marker._read(member=me, entity_id=payload.entity_id, read_until=until)
    return marker


# -- reactions --------------------------------------------------------------------------------


@module.reaction("talky.Message.Posted", "talky.Message.Edited")
def follow_up(ctx: ReactionCtx, ev: StoredEvent) -> None:
    """Posters and mentioned members follow; a post also runs the lazy retention purge."""
    data = ev.data
    if ev.event_type == "talky.Message.Posted":
        entity_id = data["entity_id"]
        posters = [data["author"]]
    else:
        entity_id = ev.access_object.removeprefix("entity:")
        posters = []
    ctx.dispatch(
        "talky.Conversation",
        "auto_follow",
        {"entity_id": entity_id, "posters": posters, "mentioned": list(data.get("notified") or [])},
    )
    if ev.event_type == "talky.Message.Posted":
        _purge_expired(ctx)


def _purge_expired(ctx: ReactionCtx) -> None:
    """Expire messages past the retention age: a cheap indexed probe when there are none."""
    cutoff = _cutoff(ctx)
    m = messages
    with ctx.module.read_connection() as conn:
        ids = (
            conn.execute(select(m.c.id).where(m.c.posted_at < cutoff).order_by(m.c.posted_at).limit(PURGE_BATCH))
            .scalars()
            .all()
        )
    for mid in ids:
        ctx.dispatch("talky.Message", "expire", {"reason": "retention"}, aggregate_id=mid)


@module.reaction("talky.Conversation.Pruned")
def prune_up(ctx: ReactionCtx, ev: StoredEvent) -> None:
    before = _when(ev.data["before"])
    m = messages
    with ctx.module.read_connection() as conn:
        ids = (
            conn.execute(select(m.c.id).where(m.c.entity_id == ev.data["entity_id"], m.c.posted_at < before))
            .scalars()
            .all()
        )
    for mid in ids:
        ctx.dispatch("talky.Message", "expire", {"reason": "prune"}, aggregate_id=mid)


@module.reaction("talky.Message.Deleted", "talky.Message.Expired")
def shred(ctx: ReactionCtx, ev: StoredEvent) -> None:
    """Release the message's images (unless another message of the conversation shows them),
    then erase its key."""
    msg = ctx.load(Message, ev.stream_id)
    obj = _entity(msg.entity_id)
    shas = {a.sha256 for a in msg.attachments}
    if shas:
        m = messages
        with ctx.module.read_connection() as conn:
            others = conn.execute(
                select(m.c.attachments).where(
                    m.c.entity_id == msg.entity_id, m.c.id != ev.stream_id, m.c.deleted.is_(False)
                )
            ).scalars()
            used = {a.get("sha256") for row in others for a in (row or [])}
        for sha in sorted(shas - used):
            ctx.module.release_blob(sha, ATTACHMENTS_PURPOSE, obj)
    ctx.module.erase_subjects([msg.data_subject])


# -- projection -------------------------------------------------------------------------------

metadata = MetaData()
conversations_table = Table(
    "talky_conversations",
    metadata,
    Column("entity_id", String(36), primary_key=True),
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("last_message_at", DateTime(timezone=True), nullable=True),
    Column("prune_before", DateTime(timezone=True), nullable=True),
)
messages = Table(
    "talky_messages",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("entity_id", String(36), nullable=False),
    Column("author", String(64), nullable=False),
    Column("body", Text, nullable=True),  # None once deleted or erased
    Column("mentions", JSON, nullable=False),
    Column("attachments", JSON, nullable=False),
    Column("reply_to", String(36), nullable=True),
    Column("thread_root", String(36), nullable=True),
    Column("asked_entity_id", String(36), nullable=True),
    Column("posted_at", DateTime(timezone=True), nullable=False),
    Column("edited_at", DateTime(timezone=True), nullable=True),
    Column("deleted", Boolean, nullable=False),
)
followers_table = Table(
    "talky_followers",
    metadata,
    Column("entity_id", String(36), primary_key=True),
    Column("member", String(64), primary_key=True),
    Column("level", String(16), nullable=False),
)
reactions_table = Table(
    "talky_reactions",
    metadata,
    Column("message_id", String(36), primary_key=True),
    Column("member", String(64), primary_key=True),
    Column("emoji", String(32), primary_key=True),
)
mentions_table = Table(
    "talky_mentions",
    metadata,
    Column("message_id", String(36), primary_key=True),
    Column("member", String(64), primary_key=True),
    Column("entity_id", String(36), nullable=False),
    Column("posted_at", DateTime(timezone=True), nullable=False),
)
read_markers = Table(
    "talky_read_markers",
    metadata,
    Column("member", String(64), primary_key=True),
    Column("entity_id", String(36), primary_key=True),
    Column("read_until", DateTime(timezone=True), nullable=False),
)


class ConversationsProjection(Projection):
    name = "talky.conversations"
    metadata = metadata
    holds_personal_data = True  # message bodies, mentions and attachments
    event_types = frozenset(
        {
            "talky.Message.Posted",
            "talky.Message.Edited",
            "talky.Message.Deleted",
            "talky.Message.Expired",
            "talky.Message.Reacted",
            "talky.Message.Unreacted",
            "talky.Conversation.Started",
            "talky.Conversation.Followed",
            "talky.Conversation.Unfollowed",
            "talky.Conversation.Pruned",
            "talky.ReadMarker.Read",
            "talky.ReadMarker.Advanced",
        }
    )

    def handle(self, conn, ev: StoredEvent) -> None:
        data, mid = ev.data, ev.stream_id
        m = messages
        match ev.event_type:
            case "talky.Message.Posted":
                conn.execute(
                    insert(m).values(
                        id=mid,
                        entity_id=data["entity_id"],
                        author=data["author"],
                        body=data.get("body"),
                        mentions=list(data.get("mentions") or []),
                        attachments=list(data.get("attachments") or []),
                        reply_to=data.get("reply_to"),
                        thread_root=data.get("thread_root"),
                        asked_entity_id=data.get("asked_entity_id"),
                        posted_at=ev.occurred_at,
                        edited_at=None,
                        deleted=False,
                    )
                )
                self._conversation(conn, data["entity_id"], ev.occurred_at, message=True)
                self._mentioned(conn, mid, data["entity_id"], data.get("notified") or [], ev.occurred_at)
            case "talky.Message.Edited":
                row = conn.execute(select(m.c.entity_id, m.c.posted_at).where(m.c.id == mid)).first()
                conn.execute(
                    update(m)
                    .where(m.c.id == mid)
                    .values(body=data.get("body"), mentions=list(data.get("mentions") or []), edited_at=ev.occurred_at)
                )
                if row is not None:
                    self._mentioned(conn, mid, row.entity_id, data.get("notified") or [], row.posted_at)
            case "talky.Message.Deleted":
                conn.execute(update(m).where(m.c.id == mid).values(body=None, mentions=[], deleted=True))
                conn.execute(delete(mentions_table).where(mentions_table.c.message_id == mid))
                conn.execute(delete(reactions_table).where(reactions_table.c.message_id == mid))
            case "talky.Message.Expired":
                conn.execute(delete(m).where(m.c.id == mid))
                conn.execute(delete(mentions_table).where(mentions_table.c.message_id == mid))
                conn.execute(delete(reactions_table).where(reactions_table.c.message_id == mid))
            case "talky.Message.Reacted":
                r = reactions_table
                key = and_(r.c.message_id == mid, r.c.member == data["member"], r.c.emoji == data["emoji"])
                if conn.execute(select(r.c.message_id).where(key)).first() is None:
                    conn.execute(insert(r).values(message_id=mid, member=data["member"], emoji=data["emoji"]))
            case "talky.Message.Unreacted":
                r = reactions_table
                conn.execute(
                    delete(r).where(r.c.message_id == mid, r.c.member == data["member"], r.c.emoji == data["emoji"])
                )
            case "talky.Conversation.Started":
                self._conversation(conn, data["entity_id"], ev.occurred_at, message=False)
            case "talky.Conversation.Followed":
                f = followers_table
                key = and_(f.c.entity_id == data["entity_id"], f.c.member == data["member"])
                if conn.execute(select(f.c.member).where(key)).first() is None:
                    conn.execute(
                        insert(f).values(entity_id=data["entity_id"], member=data["member"], level=data["level"])
                    )
                else:
                    conn.execute(update(f).where(key).values(level=data["level"]))
            case "talky.Conversation.Unfollowed":
                f = followers_table
                conn.execute(delete(f).where(f.c.entity_id == data["entity_id"], f.c.member == data["member"]))
            case "talky.Conversation.Pruned":
                c = conversations_table
                conn.execute(
                    update(c).where(c.c.entity_id == data["entity_id"]).values(prune_before=_when(data["before"]))
                )
            case "talky.ReadMarker.Read" | "talky.ReadMarker.Advanced":
                r = read_markers
                key = and_(r.c.member == data["member"], r.c.entity_id == data["entity_id"])
                until = _when(data["read_until"])
                if conn.execute(select(r.c.member).where(key)).first() is None:
                    conn.execute(insert(r).values(member=data["member"], entity_id=data["entity_id"], read_until=until))
                else:
                    conn.execute(update(r).where(key).values(read_until=until))

    @staticmethod
    def _conversation(conn: Any, entity_id: str, when: datetime, *, message: bool) -> None:
        c = conversations_table
        row = conn.execute(select(c.c.entity_id).where(c.c.entity_id == entity_id)).first()
        if row is None:
            conn.execute(
                insert(c).values(
                    entity_id=entity_id, started_at=when, last_message_at=when if message else None, prune_before=None
                )
            )
        elif message:
            conn.execute(update(c).where(c.c.entity_id == entity_id).values(last_message_at=when))

    @staticmethod
    def _mentioned(conn: Any, message_id: str, entity_id: str, members: Iterable[str], posted_at: datetime) -> None:
        t = mentions_table
        for member in members:
            exists = conn.execute(select(t.c.member).where(t.c.message_id == message_id, t.c.member == member)).first()
            if exists is None:
                conn.execute(
                    insert(t).values(message_id=message_id, member=member, entity_id=entity_id, posted_at=posted_at)
                )


module.projection(ConversationsProjection())


# -- queries ----------------------------------------------------------------------------------

_PROJECTIONS = ("talky.conversations",)


def _shown(ctx: QueryCtx, table: Any = None) -> Any:
    """Messages still shown: younger than the retention age and not pruned (hidden at once,
    before the purge erases them)."""
    m = messages if table is None else table
    c = conversations_table
    pruned = select(c.c.prune_before).where(c.c.entity_id == m.c.entity_id).scalar_subquery()
    return and_(m.c.posted_at >= _cutoff(ctx, ctx.conn), or_(pruned.is_(None), m.c.posted_at >= pruned))


def _may(ctx: QueryCtx, permission: str, entity_id: str) -> bool:
    return ctx.module.allows(ctx.principal, permission, _entity(entity_id))


def _marker(ctx: QueryCtx, member: str, entity_id: str) -> datetime | None:
    r = read_markers
    return ctx.conn.execute(
        select(r.c.read_until).where(r.c.member == member, r.c.entity_id == entity_id)
    ).scalar_one_or_none()


def _unread(ctx: QueryCtx, member: str, entity_id: str) -> int:
    m = messages
    q = select(func.count()).where(
        m.c.entity_id == entity_id, m.c.author != member, m.c.deleted.is_(False), _shown(ctx)
    )
    until = _marker(ctx, member, entity_id)
    if until is not None:
        q = q.where(m.c.posted_at > until)
    return int(ctx.conn.execute(q).scalar_one())


@module.query(contract.conversation_for, permission=PERM_READ, projections=_PROJECTIONS)
def conversation_for(ctx: QueryCtx, params: contract.EntityParams) -> ConversationInfo:
    """The conversation to show for an entity: its own, else the closest ancestor's the caller
    may read, else none (with what the caller may start)."""
    from tgzr.orgs.org.builtin.entities import ancestors as a

    asked = params.entity_id
    if not _may(ctx, PERM_READ, asked):
        raise AggregateNotFound(asked)
    c = conversations_table
    chain = ctx.conn.execute(
        select(a.c.ancestor_id)
        .select_from(a.join(c, c.c.entity_id == a.c.ancestor_id))
        .where(a.c.descendant_id == asked)
        .order_by(a.c.depth)
    ).scalars()
    shown = next((e for e in chain if e == asked or _may(ctx, PERM_READ, e)), None)
    here = shown or asked
    me = ctx.member_id
    f = followers_table
    level = (
        ctx.conn.execute(select(f.c.level).where(f.c.entity_id == here, f.c.member == me)).scalar_one_or_none()
        if me is not None and shown is not None
        else None
    )
    followers = int(ctx.conn.execute(select(func.count()).where(f.c.entity_id == here)).scalar_one()) if shown else 0
    names = _entity_names(ctx, [asked] + ([shown] if shown else []))
    kind = _entity_kinds(ctx, [here]).get(here, ("", ""))
    return ConversationInfo(
        asked_entity_id=asked,
        asked_entity_name=names.get(asked, ""),
        entity_id=shown,
        entity_name=names.get(shown, "") if shown else "",
        entity_type=kind[0],
        entity_icon=kind[1],
        exists=shown == asked,
        is_ancestor=shown is not None and shown != asked,
        can_post=_may(ctx, PERM_POST, here),
        can_create=_may(ctx, PERM_CREATE, asked),
        can_moderate=_may(ctx, PERM_MODERATE, here),
        can_mention_here=_may(ctx, PERM_HERE, here),
        attachments_enabled=_attachments_enabled(ctx, here, ctx.conn),
        max_image_bytes=ctx.module.max_blob_bytes,
        retention_days=_retention_days(ctx, ctx.conn),
        level=level,  # type: ignore[arg-type]
        followers=followers,
        unread=_unread(ctx, me, shown) if me is not None and shown is not None else 0,
        read_until=_maybe_utc(_marker(ctx, me, shown)) if me is not None and shown is not None else None,
        me=me,
    )


def _rows(ctx: QueryCtx, found: list[Any]) -> list[MessageRow]:
    """MessageRows for projection rows: authors, reply previews, thread counts, reactions."""
    if not found:
        return []
    m, r = messages, reactions_table
    ids = [row.id for row in found]
    reply_ids = {row.reply_to for row in found if row.reply_to}
    replies = {
        row.id: row
        for row in ctx.conn.execute(
            select(m.c.id, m.c.author, m.c.body, m.c.deleted).where(m.c.id.in_(reply_ids), _shown(ctx))
        )
    }
    threads = {
        root: (int(n), last)
        for root, n, last in ctx.conn.execute(
            select(m.c.thread_root, func.count(), func.max(m.c.posted_at))
            .where(m.c.thread_root.in_(ids), _shown(ctx))
            .group_by(m.c.thread_root)
        )
    }
    reactions: dict[str, dict[str, list[str]]] = {}
    for mid, member, emoji in ctx.conn.execute(
        select(r.c.message_id, r.c.member, r.c.emoji).where(r.c.message_id.in_(ids)).order_by(r.c.emoji, r.c.member)
    ):
        reactions.setdefault(mid, {}).setdefault(emoji, []).append(member)
    authors = {row.author for row in found} | {row.author for row in replies.values()}
    names = ctx.module.member_names(authors)
    out = []
    for row in found:
        reply = None
        if row.reply_to:
            src = replies.get(row.reply_to)
            reply = ReplyPreview(
                id=row.reply_to,
                author=src.author if src else "",
                author_name=_author_name(names, src.author) if src else "",
                excerpt=(src.body or "")[:200]
                if src is not None and not src.deleted and src.body is not None
                else None,
            )
        count, last = threads.get(row.id, (0, None))
        out.append(
            MessageRow(
                id=row.id,
                entity_id=row.entity_id,
                author=row.author,
                author_name=_author_name(names, row.author),
                body=row.body,
                mentions=list(row.mentions or []),
                attachments=[Attachment.model_validate(x) for x in row.attachments or []],
                reply_to=reply,
                thread_root=row.thread_root,
                thread_count=count,
                last_thread_at=_maybe_utc(last),
                reactions=reactions.get(row.id, {}),
                asked_entity_id=row.asked_entity_id,
                posted_at=_utc(row.posted_at),
                edited_at=_maybe_utc(row.edited_at),
                deleted=bool(row.deleted),
            )
        )
    return out


@module.query(contract.timeline, permission=PERM_READ, projections=_PROJECTIONS, on=_on_payload_entity)
def timeline(ctx: QueryCtx, params: contract.TimelineParams) -> list[MessageRow]:
    """A page of a conversation, oldest first; ``before`` pages back, ``thread_root`` gives a
    thread's replies instead of the main timeline (whose rows carry their thread counts)."""
    m = messages
    q = select(m).where(m.c.entity_id == params.entity_id, _shown(ctx))
    q = q.where(m.c.thread_root == params.thread_root if params.thread_root else m.c.thread_root.is_(None))
    if params.before is not None:
        q = q.where(m.c.posted_at < _utc(params.before))
    found = list(ctx.conn.execute(q.order_by(m.c.posted_at.desc(), m.c.id.desc()).limit(params.limit)))
    found.reverse()
    return _rows(ctx, found)


@module.query(contract.message, permission=PERM_READ, projections=_PROJECTIONS)
def message(ctx: QueryCtx, params: contract.IdParams) -> MessageRow:
    m = messages
    row = ctx.conn.execute(select(m).where(m.c.id == params.id, _shown(ctx))).first()
    if row is None or not _may(ctx, PERM_READ, row.entity_id):
        raise AggregateNotFound(params.id)
    return _rows(ctx, [row])[0]


def _author_name(names: dict[str, str], author: str) -> str:
    """The author's name. The org forgets a removed member whose email is invited again: their
    messages stay, without showing the member id."""
    return names.get(author) or DELETED_USER


def _entity_names(ctx: QueryCtx, ids: Iterable[str]) -> dict[str, str]:
    from tgzr.orgs.org.builtin.entities import tree

    wanted = list(set(ids))
    if not wanted:
        return {}
    return {r.id: r.name for r in ctx.conn.execute(select(tree.c.id, tree.c.name).where(tree.c.id.in_(wanted)))}


def _entity_kinds(ctx: QueryCtx, ids: Iterable[str]) -> dict[str, tuple[str, str]]:
    """What entities are, for people: the title and the icon of their type."""
    from tgzr.orgs.org.builtin.entities import entity_types_table as types
    from tgzr.orgs.org.builtin.entities import tree

    wanted = list(set(ids))
    if not wanted:
        return {}
    stmt = select(tree.c.id, tree.c.type, types.c.title, types.c.icon).select_from(
        tree.outerjoin(types, types.c.name == tree.c.type)
    )
    found = ctx.conn.execute(stmt.where(tree.c.id.in_(wanted)))
    return {r.id: (r.title or r.type, r.icon or "") for r in found}


@module.query(contract.conversations, permission=PERM_READ, projections=_PROJECTIONS)
def conversations(ctx: QueryCtx, params: NoParams) -> list[ConversationRow]:
    """The caller's conversations: those followed, and those with unread mentions; most recent first."""
    me = _member_id(ctx)
    f, t, c = followers_table, mentions_table, conversations_table
    levels = dict(ctx.conn.execute(select(f.c.entity_id, f.c.level).where(f.c.member == me)).all())
    markers = dict(
        ctx.conn.execute(
            select(read_markers.c.entity_id, read_markers.c.read_until).where(read_markers.c.member == me)
        ).all()
    )
    mention_rows = ctx.conn.execute(select(t.c.entity_id, t.c.posted_at).where(t.c.member == me, _shown(ctx, t))).all()
    unread_mentions: dict[str, int] = {}
    for eid, posted in mention_rows:
        until = markers.get(eid)
        if until is None or posted > until:
            unread_mentions[eid] = unread_mentions.get(eid, 0) + 1
    ids = set(levels) | set(unread_mentions)
    if not ids:
        return []
    rows = ctx.conn.execute(
        select(c.c.entity_id, c.c.last_message_at).where(c.c.entity_id.in_(ids), ctx.visible(c.c.entity_id, PERM_READ))
    ).all()
    names = _entity_names(ctx, [r.entity_id for r in rows])
    kinds = _entity_kinds(ctx, [r.entity_id for r in rows])
    out = [
        ConversationRow(
            entity_id=r.entity_id,
            entity_name=names.get(r.entity_id, ""),
            entity_type=kinds.get(r.entity_id, ("", ""))[0],
            entity_icon=kinds.get(r.entity_id, ("", ""))[1],
            last_message_at=_maybe_utc(r.last_message_at),
            unread=_unread(ctx, me, r.entity_id),
            unread_mentions=unread_mentions.get(r.entity_id, 0),
            level=levels.get(r.entity_id),  # type: ignore[arg-type]
        )
        for r in rows
    ]
    epoch = datetime.min.replace(tzinfo=UTC)
    out.sort(key=lambda x: x.last_message_at or epoch, reverse=True)
    return out


@module.query(contract.mentions, permission=PERM_READ, projections=_PROJECTIONS)
def mentions(ctx: QueryCtx, params: NoParams) -> list[MentionRow]:
    """The messages mentioning the caller, newest first (the last 100)."""
    me = _member_id(ctx)
    t, m = mentions_table, messages
    q = (
        select(m)
        .select_from(t.join(m, m.c.id == t.c.message_id))
        .where(t.c.member == me, _shown(ctx), ctx.visible(m.c.entity_id, PERM_READ))
        .order_by(m.c.posted_at.desc())
        .limit(100)
    )
    found = list(ctx.conn.execute(q))
    markers = dict(
        ctx.conn.execute(
            select(read_markers.c.entity_id, read_markers.c.read_until).where(read_markers.c.member == me)
        ).all()
    )
    names = _entity_names(ctx, [r.entity_id for r in found])
    return [
        MentionRow(
            message=row,
            entity_name=names.get(row.entity_id, ""),
            unread=markers.get(row.entity_id) is None or row.posted_at > _utc(markers[row.entity_id]),
        )
        for row in _rows(ctx, found)
    ]


@module.query(contract.check_mentions, permission=PERM_POST, projections=_PROJECTIONS, on=_on_payload_entity)
def check_mentions(ctx: QueryCtx, params: contract.MentionCheck) -> list[MentionWarning]:
    """What the composer warns about before sending: mentioned members who cannot read the
    conversation, groups partly out, ``@here`` without ``talky:here``."""
    f = followers_table
    followers = dict(ctx.conn.execute(select(f.c.member, f.c.level).where(f.c.entity_id == params.entity_id)).all())
    stand_in = _Followers(params.entity_id, followers)
    _, warnings = _resolve_mentions(ctx, params.entity_id, mention_tokens(params.body), ctx.member_id or "", stand_in)  # type: ignore[arg-type]
    return warnings


class _Followers:
    """What ``_resolve_mentions`` reads of a conversation, from the projection."""

    def __init__(self, entity_id: str, followers: dict[str, str]):
        self.entity_id = entity_id
        self.followers = followers


def _attention(ctx: QueryCtx) -> int:
    """Unread mentions (the desktop badge)."""
    member = ctx.member_id
    if member is None:
        return 0
    t, r = mentions_table, read_markers
    until = select(r.c.read_until).where(r.c.member == member, r.c.entity_id == t.c.entity_id).scalar_subquery()
    q = select(func.count()).where(t.c.member == member, _shown(ctx, t), or_(until.is_(None), t.c.posted_at > until))
    return int(ctx.conn.execute(q).scalar_one())


module.attention = _attention
