"""The client's live channel (V3-D77, client API 3.6; modes 3.7): typing, presence, never stored.

One ``/live/stream`` connection per client, like the event stream. Apps:

* follow a topic with ``@app.on_live("talky.typing")``: the handler (sync or async) gets
  each signal (``{"topic", "object", "sender", "data", "ts"}``) in the client's event
  loop, for every object the client watches on that topic;
* choose the objects with ``app.context.live.watch("talky.typing", "entity:42")`` and
  ``unwatch(...)`` (counted: two watchers of one key need two unwatches). Watching
  reconnects the stream with the new topics; nothing said in between is replayed;
* send with ``app.context.live.publish(topic, object, data)`` (blocking: call it from
  ``run.io_bound``);
* ``online`` is the set of member ids online (focused ones included). ``org.presence`` is
  watched as soon as an app follows it, and the set is filled from ``/live/presence`` on each
  connection;
* ``presence`` (3.7) maps each member seen to ``online`` or ``focused`` (V3-D82); ``focused``
  is the set of focused members. Hidden members look offline;
* ``mode`` and ``mode_until`` are the signed-in member's own mode; ``set_mode(mode, until)``
  (blocking) changes it. The client sets it again on each connection: the org keeps modes in
  memory only.

A topic the org refuses (the member may not read its object, or no longer may) is dropped and
the others are followed: one forbidden conversation never stops typing and presence for the
rest. A dropped topic is asked for again when it is watched again or when the client signs in.
"""

from __future__ import annotations

import inspect
import logging
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from tgzr.orgs.connect.session import AccessRevoked

log = logging.getLogger(__name__)

PRESENCE_TOPIC = "org.presence"
PRESENCE_KEY = (PRESENCE_TOPIC, "org:self")
REVOKED_RETRY = 1.0  # seconds before connecting again after the org revoked a topic


def _refused_keys(error: Exception, keys: list[tuple[str, str]]) -> set[tuple[str, str]]:
    """The topics a ``permission_denied`` answer of ``/live/stream`` names (its ``object``:
    ``"topic@object, ..."``), among ``keys``. Empty for any other error."""
    problem = getattr(error, "problem", None)
    if problem is None or getattr(problem, "code", None) != "permission_denied":
        return set()
    named = {part.strip() for part in str(problem.get("object") or "").split(",")}
    return {k for k in keys if f"{k[0]}@{k[1]}" in named}


@dataclass(frozen=True)
class LiveHandler:
    """An app's subscription to a live topic (``@app.on_live``)."""

    topic: str
    fn: Callable[[dict[str, Any]], Any]


class LiveClient:
    """The live connection of one signed-in client (a background thread)."""

    def __init__(
        self,
        session: Any,
        *,
        handlers: Callable[[], Iterable[LiveHandler]] = list,
        dispatch: Callable[[Callable[[], None]], None] = lambda fn: fn(),
    ) -> None:
        self.session = session
        self.handlers = handlers
        self.dispatch = dispatch
        self.presence: dict[str, str] = {}  # member -> online | focused
        self.mode = "online"  # the signed-in member's own mode
        self.mode_until: float | None = None
        self.error: str | None = None
        self._watched: Counter[tuple[str, str]] = Counter()
        self.refused: set[tuple[str, str]] = set()  # dropped: the org refused them
        self._lock = threading.Lock()
        self._stream: Any = None
        self._thread: threading.Thread | None = None
        self._active = False
        self._generation = 0  # each restart's number: only the newest one's stream is kept

    @property
    def online(self) -> set[str]:
        """Members online (focused included)."""
        return set(self.presence)

    @property
    def focused(self) -> set[str]:
        return {m for m, mode in self.presence.items() if mode == "focused"}

    def current_mode(self) -> str:
        """The own mode, ``online`` once its time is over."""
        if self.mode != "online" and self.mode_until is not None and time.time() >= self.mode_until:
            self.mode, self.mode_until = "online", None
        return self.mode

    def set_mode(self, mode: str, until: float | None = None) -> None:
        """Set the signed-in member's presence mode (blocking: call it from ``run.io_bound``)."""
        self.session.live_set_presence(mode, until if mode != "online" else None)
        self.mode, self.mode_until = mode, (until if mode != "online" else None)

    # -- what to follow --------------------------------------------------------------

    def keys(self) -> list[tuple[str, str]]:
        with self._lock:
            keys = {k for k, n in self._watched.items() if n > 0}
            refused = set(self.refused)
        if any(h.topic == PRESENCE_TOPIC for h in self.handlers()):
            keys.add(PRESENCE_KEY)
        return sorted(keys - refused)

    def watch(self, topic: str, obj: str) -> None:
        with self._lock:
            self._watched[(topic, obj)] += 1
            retry = (topic, obj) in self.refused  # watched again: the member may read it now
            self.refused.discard((topic, obj))
            new = self._watched[(topic, obj)] == 1 or retry
        if new:
            self._restart()

    def unwatch(self, topic: str, obj: str) -> None:
        with self._lock:
            if self._watched[(topic, obj)] <= 0:
                return
            self._watched[(topic, obj)] -= 1
            gone = self._watched[(topic, obj)] == 0
            if gone:
                del self._watched[(topic, obj)]
                if (topic, obj) in self.refused:  # not followed anyway
                    self.refused.discard((topic, obj))
                    gone = False
        if gone:
            self._restart()

    def publish(self, topic: str, obj: str, data: Mapping[str, Any] | None = None) -> None:
        """Blocking: send a signal (``POST /live/publish``)."""
        self.session.live_publish(topic, obj, data)

    # -- lifecycle -------------------------------------------------------------------

    def follow(self, signed_in: bool) -> None:
        if signed_in:
            self.start()
        else:
            self.stop()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def connected(self) -> bool:
        stream = self._stream
        return stream is not None and bool(getattr(stream, "connected", False))

    def start(self) -> None:
        with self._lock:
            self._active = True
            self.refused.clear()  # signed in (maybe as someone else): ask for every topic again
        self._restart()

    def stop(self) -> None:
        with self._lock:
            self._active = False
            stream, self._stream = self._stream, None
        if stream is not None:
            stream.close()

    def _restart(self) -> None:
        with self._lock:
            if not self._active:
                return
            stream, self._stream = self._stream, None
            self._generation += 1
            generation = self._generation
        if stream is not None:
            stream.close()  # its thread ends; a new one follows the new keys
        keys = self.keys()
        if not keys:
            return
        thread = threading.Thread(target=self._run, args=(keys, generation), name="tgzr-live", daemon=True)
        self._thread = thread
        thread.start()

    def _run(self, keys: list[tuple[str, str]], generation: int = 0) -> None:
        try:
            stream = self.session.live_stream(keys)
        except Exception as e:  # noqa: BLE001 - a background thread
            self.error = str(e)
            return
        with self._lock:
            # a newer restart (watch and unwatch in a row) wins, whichever thread gets here first
            if not self._active or generation != self._generation:
                stream.close()
                return
            older, self._stream = self._stream, stream
        if older is not None:
            older.close()
        if self.current_mode() != "online":  # the org forgets modes when it restarts
            try:
                self.session.live_set_presence(self.mode, self.mode_until)
            except Exception:  # noqa: BLE001 - others see us online, nothing worse
                log.debug("live: setting the presence mode failed", exc_info=True)
        if PRESENCE_KEY in keys:
            try:
                self.presence = dict(self.session.live_presence())
            except Exception:  # noqa: BLE001 - presence fills in from signals anyway
                log.debug("live: /live/presence failed", exc_info=True)
        try:
            for signal in stream:
                self._on_signal(signal)
        except AccessRevoked:
            # the org no longer lets the member read one of the topics: connect again, and the
            # org's refusal names it (or the stream is accepted again)
            if self._stream is stream:
                time.sleep(REVOKED_RETRY)
                if self._stream is stream:
                    self._restart()
        except Exception as e:  # noqa: BLE001 - a background thread: the app works without live signals
            if self._stream is not stream:
                return
            refused = _refused_keys(e, keys)
            if refused:
                with self._lock:
                    self.refused |= refused
                log.info(
                    "live: not allowed on %s: following the other topics",
                    ", ".join(f"{t}@{o}" for t, o in sorted(refused)),
                )
                self._restart()
                return
            self.error = str(e)
            log.warning("live channel stopped (%s): no typing or presence signals", e)

    def _on_signal(self, signal: dict[str, Any]) -> None:
        topic = signal.get("topic")
        if topic == PRESENCE_TOPIC and signal.get("sender"):
            state = signal.get("data", {}).get("state")
            presence = dict(self.presence)  # replaced, never changed: other threads read it
            if state in ("online", "focused"):
                presence[signal["sender"]] = state
            else:
                presence.pop(signal["sender"], None)
            self.presence = presence
        for handler in self.handlers():
            if handler.topic == topic:
                self.dispatch(lambda h=handler: self._call(h, signal))

    @staticmethod
    def _call(handler: LiveHandler, signal: dict[str, Any]) -> None:
        try:
            result = handler.fn(signal)
            if inspect.isawaitable(result):
                from nicegui import background_tasks

                background_tasks.create(result, name="tgzr-live")  # type: ignore[arg-type]
        except Exception:  # noqa: BLE001 - one app's handler never stops the others
            log.exception("live handler %r failed", getattr(handler.fn, "__qualname__", handler.fn))
