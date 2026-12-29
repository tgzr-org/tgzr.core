"""The ``NiceApp``, its action contexts, and the state its panel follows (V3-D76, talky.md).

One client process serves one user: the conversation the panel shows is process-wide, opened by
the "Talk about this" action and kept until another one is opened. The org's events (a message
posted, edited, reacted to) and the live channel (typing) move :attr:`State.version`; the panel
follows it. No polling of the org.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
import weakref
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from nicegui import run
from pydantic import BaseModel, Field
from tgzr.edge.nice_client.apps import NiceApp, Panel, ShellLayout
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.host import Host
from tgzr.edge.nice_client.user_documents import DocumentInvalid
from tgzr.orgs.contract.builtins import avatar, entities
from tgzr.orgs.modules.talky import contract
from tgzr.orgs.modules.talky.contract import ConversationInfo, MessageRow

log = logging.getLogger("tgzr.edge.nice_apps.talky")

app = NiceApp(
    "talky",
    title="Talky",
    description="Conversations about entities, in the right drawer: open one with “Talk about this”.",
    icon="forum",
    client_api=">=4,<5",  # 3.6: show_right_panel, on_live, require_agreement; 3.7: presence modes
    layout=ShellLayout(left_drawer=Panel(open=False)),  # the pages have their own tabs: the drawer starts closed
)
host = app.require(Host)


class Preferences(BaseModel):
    """The member's preferences (a user document: they follow them to their other machines)."""

    hover_actions: bool = Field(
        default=True, description="Reactions, reply and open thread while hovering a message (large view)"
    )


preferences = app.document("preferences", Preferences)


def current_preferences() -> Preferences:
    try:
        return preferences.load()
    except DocumentInvalid as e:
        log.warning("talky: using the default preferences: %s", e)
        return Preferences()


@preferences.on_change
def _preferences_changed(_value: Preferences) -> None:  # on another machine: open views follow
    for conv in list(_open):
        conv.changed()


@dataclass(frozen=True)
class MessageRef:
    """A message, as the ``talky.message`` context's actions get it."""

    id: str
    entity_id: str  # the conversation's entity
    author: str  # member id
    mine: bool = False
    deleted: bool = False
    thread_root: str | None = None  # set for a message in a thread
    view: str = ""  # the conversation view showing it (Conversation.key): the menu acts there


@dataclass(frozen=True)
class ConversationRef:
    """The conversation the composer posts in, as the ``talky.composer`` context's actions get it
    (not an ``EntityRef``: entity actions do not belong beside the message box)."""

    entity_id: str  # where the message goes
    asked_entity_id: str  # what "Talk about this" was asked for (an ancestor's conversation may show)


# Where other packages' actions show (V3-D58): part of this app's API.
composer_context = app.action_context(
    "composer",
    kind="toolbar",
    item=ConversationRef,
    title="Talky composer",
    description="Beside the message box: the conversation messages are posted in",
)
conversation_context = app.action_context(
    "conversation",
    kind="menu",
    item=ConversationRef,
    title="Talky conversation",
    description="The menu beside a conversation's title (not an EntityRef: not every entity action)",
)
entity_context = app.action_context(
    "entity",
    kind="menu",
    item=EntityRef,
    title="Entity in a message",
    description="The menu of an entity named in a message (#PX / T1): the entity's actions",
)
message_context = app.action_context(
    "message",
    kind="menu",
    item=MessageRef,
    title="Talky message",
    description="A message's menu in a conversation",
)

hover_context = app.action_context(
    "message_hover",
    kind="toolbar",
    item=MessageRef,
    title="Talky message, hovered",
    description="Beside the quick reactions while a message is hovered: icons only, so give a tooltip",
)

TYPING_SECONDS = 6.0  # someone is typing for this long after their last signal
TYPING_EVERY = 3.0  # how often this client says it is typing, at most
MARK_READ_EVERY = 3.0


@dataclass(eq=False)
class Conversation:
    """One view's conversation: the right panel's, or a page's (each page view has its own).

    Loading methods block: run them with ``run.io_bound``. Every open conversation is reloaded
    when the org says one of its entities changed."""

    asked: EntityRef | None = None  # what was asked for
    info: ConversationInfo | None = None
    start_own: bool = False  # the member chose to start the asked entity's own conversation
    rows: list[MessageRow] = field(default_factory=list)
    thread_root: MessageRow | None = None
    thread_rows: list[MessageRow] = field(default_factory=list)
    reply_to: MessageRow | None = None
    typing: dict[str, float] = field(default_factory=dict)  # member -> until (monotonic)
    watched: str | None = None  # the live object watched for typing
    error: str = ""
    version: int = 0
    last_typing_sent: float = 0.0
    last_read: datetime | None = None
    last_read_sent: float = 0.0
    refs: dict[str, EntityRef] = field(default_factory=dict)  # entity id -> with its path
    labels: dict[str, str] = field(default_factory=dict)  # entity id -> its path, with names for people
    key: str = field(default_factory=lambda: uuid.uuid4().hex)  # names this view (MessageRef.view)

    def __post_init__(self) -> None:
        self._loading = threading.Lock()  # one load at a time: an older answer never replaces a newer one
        _open.add(self)

    def changed(self) -> None:
        self.version += 1

    @property
    def shown(self) -> str | None:
        """The entity whose conversation the timeline shows (None: nothing yet)."""
        if self.info is None or self.start_own:
            return None
        return self.info.entity_id

    @property
    def target(self) -> str | None:
        """Where the composer posts: the conversation shown, or the asked entity to start its own."""
        if self.info is None:
            return None
        if self.start_own or self.info.entity_id is None:
            return self.info.asked_entity_id
        return self.info.entity_id

    @property
    def me(self) -> str | None:
        return self.info.me if self.info is not None else None

    @property
    def asked_id(self) -> str | None:
        if self.asked is not None:
            return self.asked.id
        return self.info.asked_entity_id if self.info is not None else None

    def concerns(self, event: Any) -> bool:
        """Whether an org event changes what this view shows: one of its entities', or a
        conversation started anywhere while it shows an ancestor's or none (it may be closer)."""
        info = self.info
        if info is None:
            return False
        if event.event_type == "talky.Conversation.Started" and (info.entity_id is None or info.is_ancestor):
            return True
        mine = {f"entity:{e}" for e in (self.shown, self.target, info.asked_entity_id) if e}
        return event.access_object in mine

    def path_of(self, entity_id: str | None) -> str:
        """The entity's path (``PX / T1``), once read; empty before."""
        ref = self.refs.get(entity_id or "")
        return ref.path if ref is not None else ""

    def label_of(self, entity_id: str | None) -> str:
        """The entity's path with the names people gave (``Project X / Shot 10``), once read."""
        return self.labels.get(entity_id or "", "")

    def entity_ref(self, entity_id: str) -> EntityRef:
        return self.refs.get(entity_id) or EntityRef(id=entity_id)

    def _load_refs(self, s: Any, info: ConversationInfo) -> None:
        for entity_id in {info.asked_entity_id, info.entity_id} - {None, *self.refs}:
            try:
                chain = s.q(entities.path, {"id": entity_id})
                self.refs[entity_id] = EntityRef.from_path(chain)
                self.labels[entity_id] = entities.PATH_SEPARATOR.join(row.name or row.code for row in chain)
            except Exception as e:  # noqa: BLE001 - its name shows instead
                log.info("talky: no path for %s: %s", entity_id, e)

    def find(self, message_id: str) -> MessageRow | None:
        return next((r for r in [*self.rows, *self.thread_rows] if r.id == message_id), None)

    # -- loading ---------------------------------------------------------------------------------

    def load(self, entity_id: str, after: int | None = None) -> None:
        """Ask the org for the conversation of ``entity_id`` and its last messages (``after``:
        once the org has read that position, the member's own last command)."""
        s = session()
        if s is None:
            return
        member_changed = False
        with self._loading:
            before = self.me
            try:
                info = s.q(contract.conversation_for, {"entity_id": entity_id}, min_position=after)
                member_changed = before is not None and info.me != before
                if member_changed:  # signed in as someone else: nothing of the other member's is kept
                    self._forget()
                self.info = info
                self._load_refs(s, info)
                self._load_rows(s)
                self._load_pictures(s)
                self.error = ""
            except Exception as e:  # noqa: BLE001 - shown in the view; access changes try again
                # never show what was read before: the member may no longer read it (or is
                # someone else now)
                self._forget()
                self.info = None
                self.error = _cannot_read(e)
        self.watch_typing()  # the conversation shown now, or none
        self.changed()
        if member_changed:
            refresh_mentions(False)

    def _forget(self) -> None:
        self.refs.clear()  # someone else may not see the same parent entities
        self.labels.clear()
        self.rows = []
        self.thread_root = None
        self.thread_rows = []
        self.reply_to = None
        self.typing.clear()
        self.start_own = False
        self.last_read = None

    def _load_rows(self, s: Any) -> None:
        shown = self.shown
        self.rows = s.q(contract.timeline, {"entity_id": shown, "limit": 100}) if shown else []
        if self.thread_root is not None and shown:
            root = self.thread_root.id
            self.thread_rows = s.q(contract.timeline, {"entity_id": shown, "thread_root": root})
            self.thread_root = next((r for r in self.rows if r.id == root), None) or s.q(contract.message, {"id": root})
        else:
            self.thread_rows = []
        for row in [*self.rows, *self.thread_rows]:
            names[row.author] = row.author_name

    def _load_pictures(self, s: Any) -> None:
        """The authors' pictures, from the org's ``avatar`` module (V3-D81)."""
        authors = sorted({r.author for r in [*self.rows, *self.thread_rows]})
        if not authors:
            return
        try:
            for row in s.q(avatar.avatars, {"members": authors}):
                pictures[row.member] = row.picture
        except Exception as e:  # noqa: BLE001 - initials instead
            log.info("talky: no avatars: %s", e)

    def reload(self, after: int | None = None) -> None:
        """The conversation again (an event arrived, a message was sent: ``after`` its position)."""
        asked = self.asked_id
        if asked is not None:
            self.load(asked, after)

    def open(self, entity: EntityRef) -> None:
        """Show ``entity``'s conversation (or its closest ancestor's)."""
        self.asked = entity
        self.refs.clear()  # read again: an entity may have been renamed or moved
        self.start_own = False
        self.thread_root = None
        self.reply_to = None
        self.typing.clear()
        self.load(entity.id)

    def open_thread(self, root_id: str) -> None:
        """Show the thread of the message ``root_id``."""
        s = session()
        row = self.find(root_id) or (s.q(contract.message, {"id": root_id}) if s is not None else None)
        if row is None:
            return
        self.thread_root = row
        self.reply_to = None
        self.reload()

    def close_thread(self) -> None:
        self.thread_root = None
        self.thread_rows = []
        self.changed()

    # -- live: typing ------------------------------------------------------------------------

    def watch_typing(self) -> None:
        """Watch the live typing signals of the conversation the composer posts in."""
        live = _live()
        wanted = f"entity:{self.target}" if self.target else None
        if live is None or wanted == self.watched:
            return
        if self.watched:
            live.unwatch(contract.TYPING_TOPIC, self.watched)
        if wanted:
            live.watch(contract.TYPING_TOPIC, wanted)
        self.watched = wanted

    def close(self) -> None:
        """The view is gone: stop watching."""
        live = _live()
        if live is not None and self.watched:
            live.unwatch(contract.TYPING_TOPIC, self.watched)
        self.watched = None
        _open.discard(self)

    def say_typing(self) -> None:
        """Tell the conversation's readers this member is typing (at most every few seconds)."""
        live = _live()
        now = time.monotonic()
        if live is None or not self.target or now - self.last_typing_sent < TYPING_EVERY:
            return
        self.last_typing_sent = now
        try:
            live.publish(contract.TYPING_TOPIC, f"entity:{self.target}", {"typing": True})
        except Exception as e:  # noqa: BLE001 - typing is best effort
            log.debug("talky: typing not sent: %s", e)

    def typing_names(self) -> list[str]:
        now = time.monotonic()
        for member in [m for m, until in self.typing.items() if until < now]:
            del self.typing[member]
        return sorted(names.get(m, "someone") for m in self.typing)

    # -- read markers -------------------------------------------------------------------------

    def mark_read(self) -> None:
        """Move the read marker to the newest message shown (at most every few seconds)."""
        s = session()
        shown = self.shown
        if s is None or not shown or not (self.rows or self.thread_rows):
            return
        newest = max(r.posted_at for r in [*self.rows, *self.thread_rows])  # what the member sees
        info = self.info
        if info is not None and info.read_until is not None and _naive(newest) <= _naive(info.read_until):
            return
        now = time.monotonic()
        if self.last_read == newest or now - self.last_read_sent < MARK_READ_EVERY:
            return
        self.last_read, self.last_read_sent = newest, now
        try:
            s.c(contract.mark_read, {"entity_id": shown, "read_until": newest.isoformat()})
        except Exception as e:  # noqa: BLE001 - tried again on the next message
            log.info("talky: read marker not moved: %s", e)


_open: weakref.WeakSet[Conversation] = weakref.WeakSet()
names: dict[str, str] = {}  # member -> name, from the rows seen
pictures: dict[str, str | None] = {}  # member -> picture URL, from the avatar module (V3-D81)


@dataclass
class Inbox:
    """The member's conversations and unread mentions (the pages and the tab's badge follow it)."""

    known_mentions: set[str] = field(default_factory=set)
    unread_by_entity: dict[str, int] = field(default_factory=dict)  # entity -> unread mentions there
    version: int = 0
    presence: int = 0  # moves when someone comes online or goes offline

    def changed(self) -> None:
        self.version += 1


inbox = Inbox()
panel = Conversation()  # the right panel's: opened by "Talk about this", kept until another one is


def session() -> Any:
    return app.context.session


def _live() -> Any:
    return app.context.runtime.live if app.context is not None else None


def conversation_of(message_id: str, view: str = "") -> Conversation | None:
    """The open conversation showing a message: the view ``view`` names (a message menu's), or
    without it the first showing the message (the panel's first). The right drawer and a page
    may show the same conversation: a page's menu must act on the page's."""
    convs = [panel, *(c for c in list(_open) if c is not panel)]
    if view:
        convs = [c for c in convs if c.key == view]
    for conv in convs:
        if conv.find(message_id) is not None:
            return conv
    return None


def open_conversation(entity: EntityRef) -> None:
    """Blocking: show ``entity``'s conversation in the panel."""
    panel.open(entity)


def _cannot_read(error: Exception) -> str:
    problem = getattr(error, "problem", None)  # the client's QueryFailed keeps the org's problem
    status = getattr(error, "status", None) or getattr(problem, "status", None)
    if status in (403, 404):
        return "You cannot read this conversation."
    return f"The conversation cannot be read: {error}"


def _naive(when: datetime) -> datetime:
    return when.replace(tzinfo=None) if when.tzinfo is None else when.astimezone().replace(tzinfo=None)


def online() -> frozenset[str]:
    live = _live()
    return frozenset(live.online) if live is not None else frozenset()


def presence_of(member: str) -> str:
    """``online``, ``focused`` or ``offline`` (hidden members look offline), V3-D82."""
    live = _live()
    return live.presence.get(member, "offline") if live is not None else "offline"


def refresh_mentions(notify: bool, after: int | None = None) -> None:
    """Blocking: the member's unread mentions (``after``: once the org has read the events that
    asked for this); a desktop notification for new ones."""
    s = session()
    if s is None:
        return
    try:
        rows = s.q(contract.mentions, {}, min_position=after)
    except Exception as e:  # noqa: BLE001 - the next event tries again
        log.info("talky: mentions not read: %s", e)
        return
    unread = {r.message.id: r for r in rows if r.unread}
    new = [unread[i] for i in unread if i not in inbox.known_mentions]
    inbox.known_mentions = set(unread)
    counts: dict[str, int] = {}
    for r in unread.values():
        counts[r.message.entity_id] = counts.get(r.message.entity_id, 0) + 1
    inbox.unread_by_entity = counts
    inbox.changed()
    if not (notify and new):
        return
    by_entity: dict[str, list[Any]] = {}
    for row in new:
        by_entity.setdefault(row.entity_name or row.message.entity_id, []).append(row)
    try:
        for name, found in by_entity.items():
            who = ", ".join(sorted({r.message.author_name for r in found}))
            host.get().notify(f"Talky: {name}", f"{who} mentioned you")
    except Exception as e:  # noqa: BLE001 - no window to notify: the badge still shows
        log.info("talky: no notification: %s", e)


# -- org events and live signals ----------------------------------------------------------------


@app.connect
async def _connected() -> None:
    """A window connected (maybe after signing in as someone else): the mentions and the open
    conversations again."""
    await run.io_bound(refresh_mentions, False)
    for conv in list(_open):
        await run.io_bound(conv.reload)


@app.on_org_events("talky.Message", "talky.Conversation", "talky.ReadMarker", debounce=0.3)
async def _talky_events(events: list[Any]) -> None:
    """A message posted, edited, deleted or reacted to, someone followed, a read marker moved:
    the open conversations concerned again, the pages' lists, new mentions notified. Read once
    the org has read these events (they arrive before its projections have them)."""
    after = max((getattr(e, "position", 0) or 0 for e in events), default=0) or None
    for conv in list(_open):
        if any(conv.concerns(e) for e in events):
            await run.io_bound(conv.reload, after)
    if any(e.event_type == "talky.Message.Posted" and e.data.get("notified") for e in events) or any(
        e.event_type.startswith("talky.ReadMarker.") for e in events
    ):
        await run.io_bound(refresh_mentions, True, after)
    else:
        inbox.changed()


@app.on_org_events("access.Tuple", "org.Member", debounce=1.0)
async def _access_events(events: list[Any]) -> None:
    """Access may have changed (a relation, a group membership, a member): every open
    conversation again, so one the member could not read shows once they may (and the reverse)."""
    after = max((getattr(e, "position", 0) or 0 for e in events), default=0) or None
    for conv in list(_open):
        await run.io_bound(conv.reload, after)
    await run.io_bound(refresh_mentions, False, after)


@app.on_live(contract.TYPING_TOPIC)
def _typing(signal: dict[str, Any]) -> None:
    sender = str(signal.get("sender") or "")
    for conv in list(_open):
        if signal.get("object") != conv.watched or not sender or sender == conv.me:
            continue
        if (signal.get("data") or {}).get("typing"):
            conv.typing[sender] = time.monotonic() + TYPING_SECONDS
        else:
            conv.typing.pop(sender, None)
        conv.changed()


@app.on_live("org.presence")
def _presence(signal: dict[str, Any]) -> None:
    inbox.presence += 1  # presence dots follow
