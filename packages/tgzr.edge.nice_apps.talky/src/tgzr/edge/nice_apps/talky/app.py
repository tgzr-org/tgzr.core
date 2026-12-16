"""The ``NiceApp``, its action contexts, and the state its panel follows (V3-D76, talky.md).

One client process serves one user: the conversation the panel shows is process-wide, opened by
the "Talk about…" action and kept until another one is opened. The org's events (a message
posted, edited, reacted to) and the live channel (typing) move :attr:`State.version`; the panel
follows it. No polling of the org.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from nicegui import run
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.host import Host
from tgzr.orgs.modules.talky import contract
from tgzr.orgs.modules.talky.contract import ConversationInfo, MessageRow

log = logging.getLogger("tgzr.edge.nice_apps.talky")

app = NiceApp(
    "talky",
    title="Talky",
    description="Conversations about entities, in the right drawer: open one with “Talk about…”.",
    icon="forum",
    client_api=">=3.6,<4",  # 3.6: show_right_panel, on_live, require_agreement
)
host = app.require(Host)


@dataclass(frozen=True)
class MessageRef:
    """A message, as the ``talky.message`` context's actions get it."""

    id: str
    entity_id: str  # the conversation's entity
    author: str  # member id
    mine: bool = False
    deleted: bool = False
    thread_root: str | None = None  # set for a message in a thread


@dataclass(frozen=True)
class ConversationRef:
    """The conversation the composer posts in, as the ``talky.composer`` context's actions get it
    (not an ``EntityRef``: entity actions do not belong beside the message box)."""

    entity_id: str  # where the message goes
    asked_entity_id: str  # what "Talk about…" was asked for (an ancestor's conversation may show)


# Where other packages' actions show (V3-D58): part of this app's API.
composer_context = app.action_context(
    "composer",
    kind="toolbar",
    item=ConversationRef,
    title="Talky composer",
    description="Beside the message box: the conversation messages are posted in",
)
message_context = app.action_context(
    "message",
    kind="menu",
    item=MessageRef,
    title="Talky message",
    description="A message's menu in a conversation",
)

TYPING_SECONDS = 6.0  # someone is typing for this long after their last signal
TYPING_EVERY = 3.0  # how often this client says it is typing, at most
MARK_READ_EVERY = 3.0


@dataclass
class State:
    """Process-wide state (one client process serves one user)."""

    asked: EntityRef | None = None  # what "Talk about…" was asked for
    info: ConversationInfo | None = None
    start_own: bool = False  # the member chose to start the asked entity's own conversation
    rows: list[MessageRow] = field(default_factory=list)
    thread_root: MessageRow | None = None
    thread_rows: list[MessageRow] = field(default_factory=list)
    reply_to: MessageRow | None = None
    typing: dict[str, float] = field(default_factory=dict)  # member -> until (monotonic)
    names: dict[str, str] = field(default_factory=dict)  # member -> name, from the rows
    watched: str | None = None  # the live object watched for typing
    error: str = ""
    version: int = 0
    known_mentions: set[str] = field(default_factory=set)
    last_typing_sent: float = 0.0
    last_read: datetime | None = None
    last_read_sent: float = 0.0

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


state = State()


def session() -> Any:
    return app.context.session


# -- loading (blocking: run them with run.io_bound) ---------------------------------------------


_loading = threading.Lock()  # one load at a time: an older answer never replaces a newer one


def load(entity_id: str, after: int | None = None) -> None:
    """Ask the org for the conversation of ``entity_id`` and its last messages (``after``: once
    the org has read that position, the member's own last command)."""
    s = session()
    if s is None:
        return
    with _loading:
        _load(s, entity_id, after)


def _load(s: Any, entity_id: str, after: int | None) -> None:
    try:
        state.info = s.q(contract.conversation_for, {"entity_id": entity_id}, min_position=after)
        _load_rows()
        state.error = ""
    except Exception as e:  # noqa: BLE001 - shown in the panel; the next event tries again
        state.error = f"The conversation cannot be read: {e}"
    state.changed()


def _load_rows() -> None:
    s = session()
    shown = state.shown
    state.rows = s.q(contract.timeline, {"entity_id": shown, "limit": 100}) if shown else []
    if state.thread_root is not None and shown:
        state.thread_rows = s.q(contract.timeline, {"entity_id": shown, "thread_root": state.thread_root.id})
        state.thread_root = next((r for r in state.rows if r.id == state.thread_root.id), state.thread_root)
    else:
        state.thread_rows = []
    for row in [*state.rows, *state.thread_rows]:
        state.names[row.author] = row.author_name


def reload(after: int | None = None) -> None:
    """The conversation shown, again (an event arrived, a message was sent: ``after`` its position)."""
    if state.info is None:
        return
    load(state.info.asked_entity_id, after)


def open_conversation(entity: EntityRef) -> None:
    """Blocking: show ``entity``'s conversation (or its closest ancestor's) in the panel."""
    state.asked = entity
    state.start_own = False
    state.thread_root = None
    state.reply_to = None
    state.typing.clear()
    load(entity.id)
    watch_typing()


def watch_typing() -> None:
    """Watch the live typing signals of the conversation the composer posts in."""
    live = app.context.runtime.live if app.context is not None else None
    wanted = f"entity:{state.target}" if state.target else None
    if live is None or wanted == state.watched:
        return
    if state.watched:
        live.unwatch(contract.TYPING_TOPIC, state.watched)
    if wanted:
        live.watch(contract.TYPING_TOPIC, wanted)
    state.watched = wanted


def say_typing() -> None:
    """Blocking: tell the conversation's readers this member is typing (at most every few seconds)."""
    live = app.context.runtime.live if app.context is not None else None
    now = time.monotonic()
    if live is None or not state.target or now - state.last_typing_sent < TYPING_EVERY:
        return
    state.last_typing_sent = now
    try:
        live.publish(contract.TYPING_TOPIC, f"entity:{state.target}", {"typing": True})
    except Exception as e:  # noqa: BLE001 - typing is best effort
        log.debug("talky: typing not sent: %s", e)


def mark_read() -> None:
    """Blocking: move the read marker to the newest message shown (at most every few seconds)."""
    s = session()
    shown = state.shown
    if s is None or not shown or not state.rows:
        return
    newest = max(r.posted_at for r in state.rows)
    info = state.info
    if info is not None and info.read_until is not None and _naive(newest) <= _naive(info.read_until):
        return
    now = time.monotonic()
    if state.last_read == newest or now - state.last_read_sent < MARK_READ_EVERY:
        return
    state.last_read, state.last_read_sent = newest, now
    try:
        s.c(contract.mark_read, {"entity_id": shown, "read_until": newest.isoformat()})
    except Exception as e:  # noqa: BLE001 - tried again on the next message
        log.info("talky: read marker not moved: %s", e)


def _naive(when: datetime) -> datetime:
    return when.replace(tzinfo=None) if when.tzinfo is None else when.astimezone().replace(tzinfo=None)


def typing_names() -> list[str]:
    now = time.monotonic()
    for member in [m for m, until in state.typing.items() if until < now]:
        del state.typing[member]
    return sorted(state.names.get(m, "someone") for m in state.typing)


def online() -> frozenset[str]:
    live = app.context.runtime.live if app.context is not None else None
    return frozenset(live.online) if live is not None else frozenset()


def refresh_mentions(notify: bool) -> None:
    """Blocking: the member's unread mentions; a desktop notification for new ones."""
    s = session()
    if s is None:
        return
    try:
        rows = s.q(contract.mentions, {})
    except Exception as e:  # noqa: BLE001 - the next event tries again
        log.info("talky: mentions not read: %s", e)
        return
    unread = {r.message.id: r for r in rows if r.unread}
    new = [unread[i] for i in unread if i not in state.known_mentions]
    state.known_mentions = set(unread)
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
    await run.io_bound(refresh_mentions, False)


@app.on_org_events("talky.Message", "talky.Conversation", debounce=0.3)
async def _talky_events(events: list[Any]) -> None:
    """A message posted, edited, deleted or reacted to, someone followed: the conversation shown
    again when it is concerned; new mentions notified."""
    info = state.info
    concerned = {f"entity:{e}" for e in (state.shown, state.target, info and info.asked_entity_id) if e}
    if any(e.access_object in concerned for e in events):
        await run.io_bound(reload)
    if any(e.event_type == "talky.Message.Posted" and e.data.get("notified") for e in events):
        await run.io_bound(refresh_mentions, True)


@app.on_live(contract.TYPING_TOPIC)
def _typing(signal: dict[str, Any]) -> None:
    sender = str(signal.get("sender") or "")
    if signal.get("object") != state.watched or not sender or sender == state.me:
        return
    if (signal.get("data") or {}).get("typing"):
        state.typing[sender] = time.monotonic() + TYPING_SECONDS
    else:
        state.typing.pop(sender, None)
    state.changed()


@app.on_live("org.presence")
def _presence(signal: dict[str, Any]) -> None:
    state.changed()  # presence dots follow
