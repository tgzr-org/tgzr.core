"""The live channel (V3-D77): fire-and-forget signals that are never stored.

Typing indicators and presence change many times a second across an org; they
must not become events. A live message is::

    {"topic": "talky.typing", "object": "entity:42", "sender": "<member id>",
     "data": {...}, "ts": 1765900000.0}

- **Topics** are declared by modules (``Module(live_topics={"typing": LiveTopic(read=...,
  publish=...)})``, named ``<namespace>.<name>``) plus the built-in ``org.presence``.
  A subscription or a publish names a topic and an access object; the org checks the
  topic's permission on that object (``Org.decide``), as for events.
- **Delivery** is in memory within this process. On PostgreSQL, every publish is
  also sent with ``NOTIFY tgzr_live`` and every process delivers what the others
  send; orgs sharing a database are told apart by their key (name and schema).
- **No history:** a client that was not connected misses what was said.
- **Presence:** an open ``/live/stream`` of a member means online. The hub
  publishes ``org.presence`` when a member's first stream opens and their last one
  closes, and every :data:`HEARTBEAT` seconds for each member connected to this
  process. A member is online while a heartbeat is younger than :data:`OFFLINE_AFTER`.
- **Presence modes (V3-D82):** a member is ``online``, ``focused`` or ``hidden`` (seen
  offline), the last two until a time. :meth:`LiveHub.set_mode` publishes the mode in the
  presence signal (``{"state", "mode", "until"}``), so every process learns it; modes live in
  memory, and clients set theirs again on each connection.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Engine, text

__all__ = [
    "CHANNEL",
    "HEARTBEAT",
    "MAX_DATA_BYTES",
    "OFFLINE_AFTER",
    "MODES",
    "PRESENCE_TOPIC",
    "LiveHub",
    "LiveTopic",
    "Subscription",
]

CHANNEL = "tgzr_live"
PRESENCE_TOPIC = "org.presence"
MODES = ("online", "focused", "hidden")
HEARTBEAT = 30.0
OFFLINE_AFTER = 75.0
MAX_DATA_BYTES = 4096  # NOTIFY payloads must stay under 8000 bytes
QUEUE_SIZE = 256  # a subscriber that lags this much loses its oldest signals

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class LiveTopic:
    """A live topic a module declares: the permissions to subscribe and to publish
    on an object. ``publish=None``: only the org publishes on it."""

    read: str
    publish: str | None = None


@dataclass(eq=False)
class Subscription:
    """One ``/live/stream`` connection: the (topic, object) pairs it receives."""

    keys: frozenset[tuple[str, str]]
    member: str | None
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[dict[str, Any]] = field(default_factory=lambda: asyncio.Queue(QUEUE_SIZE))

    def put(self, msg: dict[str, Any]) -> None:
        """Thread-safe: hand a message to the subscriber's event loop."""
        try:
            self.loop.call_soon_threadsafe(self._put, msg)
        except RuntimeError:  # the loop is closed: the stream is gone
            pass

    def _put(self, msg: dict[str, Any]) -> None:
        if self.queue.full():
            try:
                self.queue.get_nowait()  # drop the oldest: signals are only worth their newest value
            except asyncio.QueueEmpty:
                pass
        self.queue.put_nowait(msg)


class LiveHub:
    """The live channel of one org, in one process."""

    def __init__(self, org_key: str, engine: Engine | None = None, *, clock: Callable[[], float] = time.time):
        self.org_key = org_key
        self._clock = clock
        self._source = uuid.uuid4().hex  # this process, to skip our own NOTIFY echoes
        self._lock = threading.Lock()
        self._subs: set[Subscription] = set()
        self._local: dict[str, int] = {}  # member -> open streams in this process
        self._seen: dict[str, float] = {}  # member -> last presence signal (any process)
        self._modes: dict[str, tuple[str, float | None]] = {}  # member -> (focused|hidden, until)
        self._engine = engine if engine is not None and engine.dialect.name == "postgresql" else None
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._listen_conn: Any = None

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        """Start the heartbeat (and the PostgreSQL listener)."""
        if self._threads:
            return
        self._stop.clear()
        beat = threading.Thread(target=self._heartbeat_loop, name="tgzr-live-heartbeat", daemon=True)
        self._threads.append(beat)
        if self._engine is not None:
            try:
                import psycopg

                _args, kwargs = self._engine.dialect.create_connect_args(self._engine.url)
                kwargs = {k: v for k, v in kwargs.items() if v is not None}
                self._listen_conn = psycopg.connect(**kwargs, autocommit=True)
                self._listen_conn.execute(f"LISTEN {CHANNEL}")
                self._threads.append(threading.Thread(target=self._listen_loop, name="tgzr-live-listen", daemon=True))
            except Exception:
                log.warning("LISTEN %s failed: live signals stay in this process", CHANNEL, exc_info=True)
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=3)
        self._threads = []
        if self._listen_conn is not None:
            try:
                self._listen_conn.close()
            except Exception:
                pass
            self._listen_conn = None

    # -- subscribing ---------------------------------------------------------

    def subscribe(
        self, keys: frozenset[tuple[str, str]], member: str | None, loop: asyncio.AbstractEventLoop
    ) -> Subscription:
        sub = Subscription(keys, member, loop)
        first = False
        with self._lock:
            self._subs.add(sub)
            if member is not None:
                self._local[member] = self._local.get(member, 0) + 1
                first = self._local[member] == 1
        if first and member is not None and self.mode_of(member)[0] != "hidden":
            self._publish_presence(member)
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        last = False
        member = sub.member
        with self._lock:
            self._subs.discard(sub)
            if member is not None and member in self._local:
                self._local[member] -= 1
                if self._local[member] <= 0:
                    del self._local[member]
                    last = True
        if last and member is not None:
            self.publish(PRESENCE_TOPIC, "org:self", {"state": "offline"}, sender=member)

    @property
    def connections(self) -> int:
        with self._lock:
            return len(self._subs)

    # -- publishing ----------------------------------------------------------

    def publish(self, topic: str, obj: str, data: dict[str, Any], *, sender: str | None) -> dict[str, Any]:
        """Deliver to this process's subscribers, and to the other processes on PostgreSQL.
        Permission checks are the caller's (the route); ``data`` must be JSON."""
        msg = {"topic": topic, "object": obj, "sender": sender, "data": data, "ts": self._clock()}
        self._deliver(msg)
        if self._engine is not None:
            payload = json.dumps({"org": self.org_key, "src": self._source, "msg": msg}, separators=(",", ":"))
            try:
                with self._engine.connect() as conn:
                    conn.execute(text("SELECT pg_notify(:c, :p)"), {"c": CHANNEL, "p": payload})
                    conn.commit()
            except Exception:
                log.warning("NOTIFY %s failed: the signal stays in this process", CHANNEL, exc_info=True)
        return msg

    def _deliver(self, msg: dict[str, Any]) -> None:
        if msg["topic"] == PRESENCE_TOPIC and msg.get("sender"):
            data, sender = msg["data"], msg["sender"]
            with self._lock:
                if data.get("mode") in ("focused", "hidden"):
                    self._modes[sender] = (data["mode"], data.get("until"))
                elif data.get("mode") == "online":
                    self._modes.pop(sender, None)
                if data.get("state") == "offline":
                    self._seen.pop(sender, None)
                else:
                    self._seen[sender] = msg["ts"]
        key = (msg["topic"], msg["object"])
        with self._lock:
            targets = [s for s in self._subs if key in s.keys]
        for s in targets:
            s.put(msg)

    # -- presence ------------------------------------------------------------

    def mode_of(self, member: str) -> tuple[str, float | None]:
        """The member's mode and until when: ``online`` once a mode's time is over."""
        with self._lock:
            mode, until = self._modes.get(member, ("online", None))
        if until is not None and self._clock() >= until:
            return "online", None
        return mode, until

    def set_mode(self, member: str, mode: str, until: float | None = None) -> None:
        """Set a member's presence mode (``until``: a timestamp, for focused and hidden)."""
        if mode not in MODES:
            raise ValueError(f"unknown presence mode {mode!r} (known: {', '.join(MODES)})")
        with self._lock:
            connected = member in self._local
            if mode == "online":
                self._modes.pop(member, None)
            else:
                self._modes[member] = (mode, until)
        if connected or mode == "hidden":
            self._publish_presence(member)

    def _publish_presence(self, member: str) -> None:
        mode, until = self.mode_of(member)
        state = "offline" if mode == "hidden" else mode
        self.publish(PRESENCE_TOPIC, "org:self", {"state": state, "mode": mode, "until": until}, sender=member)

    def presence(self) -> dict[str, str]:
        """Members seen now (connected here, or heard of within OFFLINE_AFTER) -> ``online`` or
        ``focused``. Hidden members are left out."""
        now = self._clock()
        with self._lock:
            members = set(self._local)
            members.update(m for m, t in self._seen.items() if now - t < OFFLINE_AFTER)
        found = {m: self.mode_of(m)[0] for m in sorted(members)}
        return {m: mode for m, mode in found.items() if mode != "hidden"}

    def online(self) -> list[str]:
        """Members seen now (focused included, hidden left out)."""
        return sorted(self.presence())

    def beat(self) -> None:
        """Publish one heartbeat per member connected to this process (none for hidden ones;
        a mode whose time is over goes back to online here)."""
        with self._lock:
            members = list(self._local)
            expired = [m for m, (_mode, until) in self._modes.items() if until is not None and self._clock() >= until]
            for m in expired:
                self._modes.pop(m, None)
        for m in members:
            if self.mode_of(m)[0] != "hidden":
                self._publish_presence(m)

    def _heartbeat_loop(self) -> None:
        while not self._stop.wait(HEARTBEAT):
            try:
                self.beat()
            except Exception:
                log.warning("live heartbeat failed", exc_info=True)

    def _listen_loop(self) -> None:
        conn = self._listen_conn
        while not self._stop.is_set() and conn is not None:
            try:
                for note in conn.notifies(timeout=1.0):
                    try:
                        body = json.loads(note.payload)
                    except ValueError:
                        continue
                    if body.get("org") != self.org_key or body.get("src") == self._source:
                        continue
                    msg = body.get("msg")
                    if isinstance(msg, dict) and "topic" in msg and "object" in msg:
                        self._deliver(msg)
            except Exception:
                if self._stop.is_set():
                    return
                log.warning("LISTEN %s failed", CHANNEL, exc_info=True)
                self._stop.wait(1.0)
