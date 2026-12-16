"""The client's live channel (V3-D77, client API 3.6): typing, presence, never stored.

One ``/live/stream`` connection per client, like the event stream. Apps:

* follow a topic with ``@app.on_live("talky.typing")``: the handler (sync or async) gets
  each signal (``{"topic", "object", "sender", "data", "ts"}``) in the client's event
  loop, for every object the client watches on that topic;
* choose the objects with ``app.context.live.watch("talky.typing", "entity:42")`` and
  ``unwatch(...)`` (counted: two watchers of one key need two unwatches). Watching
  reconnects the stream with the new topics; nothing said in between is replayed;
* send with ``app.context.live.publish(topic, object, data)`` (blocking: call it from
  ``run.io_bound``);
* ``online`` is the set of member ids online. ``org.presence`` is watched as soon as an
  app follows it, and the set is filled from ``/live/presence`` on each connection.
"""

from __future__ import annotations

import inspect
import logging
import threading
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

PRESENCE_TOPIC = "org.presence"
PRESENCE_KEY = (PRESENCE_TOPIC, "org:self")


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
        self.online: set[str] = set()
        self.error: str | None = None
        self._watched: Counter[tuple[str, str]] = Counter()
        self._lock = threading.Lock()
        self._stream: Any = None
        self._thread: threading.Thread | None = None
        self._active = False

    # -- what to follow --------------------------------------------------------------

    def keys(self) -> list[tuple[str, str]]:
        with self._lock:
            keys = {k for k, n in self._watched.items() if n > 0}
        if any(h.topic == PRESENCE_TOPIC for h in self.handlers()):
            keys.add(PRESENCE_KEY)
        return sorted(keys)

    def watch(self, topic: str, obj: str) -> None:
        with self._lock:
            self._watched[(topic, obj)] += 1
            new = self._watched[(topic, obj)] == 1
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
        if stream is not None:
            stream.close()  # its thread ends; a new one follows the new keys
        keys = self.keys()
        if not keys:
            return
        thread = threading.Thread(target=self._run, args=(keys,), name="tgzr-live", daemon=True)
        self._thread = thread
        thread.start()

    def _run(self, keys: list[tuple[str, str]]) -> None:
        try:
            stream = self.session.live_stream(keys)
        except Exception as e:  # noqa: BLE001 - a background thread
            self.error = str(e)
            return
        with self._lock:
            if not self._active or self._stream is not None:
                stream.close()
                return
            self._stream = stream
        if PRESENCE_KEY in keys:
            try:
                self.online = set(self.session.live_presence())
            except Exception:  # noqa: BLE001 - presence fills in from signals anyway
                log.debug("live: /live/presence failed", exc_info=True)
        try:
            for signal in stream:
                self._on_signal(signal)
        except Exception as e:  # noqa: BLE001 - a background thread: the app works without live signals
            if self._stream is stream:
                self.error = str(e)
                log.warning("live channel stopped (%s): no typing or presence signals", e)

    def _on_signal(self, signal: dict[str, Any]) -> None:
        topic = signal.get("topic")
        if topic == PRESENCE_TOPIC and signal.get("sender"):
            if signal.get("data", {}).get("state") == "offline":
                self.online.discard(signal["sender"])
            else:
                self.online.add(signal["sender"])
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
