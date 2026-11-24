"""Wake-ups for readers of the log (event-store.md, "Reading").

- The writing process signals after each commit (:meth:`Notifier.published`).
- PostgreSQL: one ``LISTEN tgzr_events`` connection per process feeds the same
  condition, so writes from other processes wake readers at once.
- SQLite (and as a safety net on PostgreSQL): a waiter re-reads
  ``MAX(position)`` once per ``poll_interval`` (1 s), which covers writes from
  other processes such as the CLI. Nothing polls in short slices.

Notifications are wake-ups only: readers always re-read the log.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy import Engine

__all__ = ["CHANNEL", "Notifier", "PgListener"]

CHANNEL = "tgzr_events"
log = logging.getLogger(__name__)


class Notifier:
    """The highest position known to this process, and a condition to wait on."""

    def __init__(self, read_max: Callable[[], int], poll_interval: float = 1.0):
        self._read_max = read_max
        self.poll_interval = poll_interval
        self._cond = threading.Condition()
        self._known = 0
        self._closed = False
        self._generation = 0  # bumped on every signal, so a waiter misses none

    @property
    def generation(self) -> int:
        with self._cond:
            return self._generation

    def wait_signal(self, since_generation: int, timeout: float) -> int:
        """Wait for any signal (publish or poke) after ``since_generation``;
        returns the current generation. Used by the follower scheduler."""
        with self._cond:
            if self._generation == since_generation and not self._closed:
                self._cond.wait(timeout)
            return self._generation

    @property
    def known(self) -> int:
        with self._cond:
            return self._known

    def published(self, position: int) -> None:
        """A commit up to ``position`` is visible (local writer or NOTIFY)."""
        with self._cond:
            if position > self._known:
                self._known = position
            self._generation += 1
            self._cond.notify_all()

    def poke(self) -> None:
        """Wake every waiter without new information (shutdown, scheduler changes)."""
        with self._cond:
            self._generation += 1
            self._cond.notify_all()

    def refresh(self) -> int:
        """Read ``MAX(position)`` from the database and publish it."""
        pos = self._read_max()
        self.published(pos)
        return pos

    def wait(self, after: int, timeout: float) -> bool:
        """Block until a position > ``after`` is known or ``timeout`` passes."""
        deadline = time.monotonic() + timeout
        next_poll = time.monotonic() + self.poll_interval
        while True:
            with self._cond:
                if self._known > after:
                    return True
                if self._closed:
                    return False
                now = time.monotonic()
                remaining = deadline - now
                if remaining <= 0:
                    return False
                self._cond.wait(max(0.0, min(remaining, next_poll - now)))
                if self._known > after:
                    return True
            if time.monotonic() >= next_poll:
                next_poll = time.monotonic() + self.poll_interval
                try:
                    if self.refresh() > after:
                        return True
                except Exception:  # the database is briefly unavailable: keep waiting
                    log.debug("notifier: MAX(position) failed", exc_info=True)

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._generation += 1
            self._cond.notify_all()


class PgListener:
    """``LISTEN tgzr_events`` on a dedicated connection, in a daemon thread."""

    def __init__(self, engine: Engine, notifier: Notifier):
        import psycopg  # PostgreSQL only: SQLite orgs need no libpq

        # The engine's own connection arguments: rendering the URL and parsing it back loses a
        # Unix-socket host (postgresql://u@/var/run/postgresql:5432/db reads as a database name).
        _args, kwargs = engine.dialect.create_connect_args(engine.url)
        kwargs = {k: v for k, v in kwargs.items() if v is not None}
        self._conn: Any = psycopg.connect(**kwargs, autocommit=True)
        self._conn.execute(f"LISTEN {CHANNEL}")
        self._notifier = notifier
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="tgzr-pg-listen", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                # The payload is not trusted as a position: orgs in other
                # schemas of the same database share the channel. Re-read this
                # org's MAX(position) instead, once per burst of notifications
                # (drained for up to 50 ms), not once per append.
                got = False
                for _note in self._conn.notifies(timeout=1.0, stop_after=1):
                    got = True
                if got:
                    for _note in self._conn.notifies(timeout=0.05):
                        pass
                    self._notifier.refresh()
            except Exception:
                if self._stop.is_set():
                    return
                log.warning("LISTEN %s failed; readers fall back to polling", CHANNEL, exc_info=True)
                self._stop.wait(1.0)

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=3)
        try:
            self._conn.close()
        except Exception:
            pass
