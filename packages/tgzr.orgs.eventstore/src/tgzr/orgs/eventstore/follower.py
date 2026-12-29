"""The log follower (event-store.md, "The log follower"; V3-D6).

One class serves every reader of the log: projections, reactions and internal
readers. It replaces V2's ``ProjectionRunner``, ``ReactionRunner`` and the
WebSocket broadcaster loop.

| Kind       | One transaction holds                                   |
|------------|---------------------------------------------------------|
| projection | the handler's table writes and the checkpoint CAS       |
| reaction   | the commands the handler produced, appended with        |
|            | ``tracking=`` (exactly once, D24), one event at a time  |
| internal   | the checkpoint (or nothing for in-memory readers)       |

Failures: a failing batch is retried event by event; a failing event is
retried with backoff (1 s, 2 s, 4 s... capped at 60 s) up to ``max_attempts``,
then the follower's policy applies: ``park`` (reactions' default) moves the
event to ``dead_letters`` and continues, ``halt`` (projections' default) stops
the follower until an admin acts (``skip``, ``retry``, ``rebuild``).

One :class:`FollowerScheduler` per process runs every follower on a small
thread pool, woken by the store's notifier. An idle follower costs nothing:
a caught-up follower records the head position as known (the fix for the busy
loop of handoff 16f).
"""

from __future__ import annotations

import logging
import threading
import time
import traceback
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, ClassVar, Generic, Literal, TypeVar

from opentelemetry import metrics, trace
from opentelemetry.trace import Link
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from sqlalchemy import Connection, func, insert, select, update
from tgzr.orgs.contract import StoredEvent

from .aggregate import OrgAggregate
from .errors import ConcurrencyError, EventStoreError, UnknownFollower
from .schema import dead_letters, followers
from .store import EventStore
from .types import (
    AppendBatch,
    AppendContext,
    EventFilter,
    Idempotency,
    NewEvent,
    StreamAppend,
    Tracking,
    Unchanged,
)

__all__ = [
    "DeadLetter",
    "FailurePolicy",
    "FollowerKind",
    "FollowerScheduler",
    "FollowerStatus",
    "InternalFollower",
    "LogFollower",
    "Projection",
    "Reaction",
    "ReactionTx",
]

log = logging.getLogger(__name__)
_tracer = trace.get_tracer("tgzr.orgs.eventstore")
_meter = metrics.get_meter("tgzr.orgs.eventstore")
_propagator = TraceContextTextMapPropagator()

FollowerKind = Literal["projection", "reaction", "internal"]
FailurePolicy = Literal["halt", "park"]
TxT = TypeVar("TxT")

# Checkpoints of caught-up followers are written at most this far behind the head.
_PERSIST_SKIP = 1000


class LogFollower(ABC, Generic[TxT]):
    """A reader of the log with a checkpoint. Subclass :class:`Projection`,
    :class:`Reaction` or :class:`InternalFollower` rather than this class."""

    name: str
    kind: ClassVar[FollowerKind]
    filter: EventFilter = EventFilter()
    batch_size: int = 100
    on_failure: FailurePolicy = "halt"
    max_attempts: int = 5
    persistent: bool = True  # False: in-memory reader, no checkpoint row

    @abstractmethod
    def handle(self, tx: TxT, events: Sequence[StoredEvent]) -> None:
        """Apply ``events``. Must not commit: the scheduler owns the transaction."""

    def start_position(self, store: EventStore) -> int:
        """Where a non-persistent follower starts in a new process."""
        return 0

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.name}>"


class Projection(LogFollower[Connection]):
    """A read model: ``handle(conn, events)`` writes tables in the transaction
    that also moves the checkpoint. ``reset(conn)`` empties them for a rebuild."""

    kind: ClassVar[FollowerKind] = "projection"
    on_failure: FailurePolicy = "halt"
    holds_personal_data: bool = False

    def reset(self, conn: Connection) -> None:
        """Empty the projection's tables (rebuild, D14). Override."""


class InternalFollower(LogFollower[Connection]):
    """A builtin reading the log (checkpoint only, or nothing when not persistent)."""

    kind: ClassVar[FollowerKind] = "internal"


@dataclass
class ReactionTx:
    """What a reaction produces for one event: aggregates to save and streams
    to append, under one :class:`AppendContext`. The scheduler appends them
    with the reaction's tracking in one transaction (exactly once)."""

    event: StoredEvent
    context: AppendContext
    aggregates: list[OrgAggregate] = field(default_factory=list[OrgAggregate])
    streams: list[StreamAppend] = field(default_factory=list[StreamAppend])
    unchanged: list[Unchanged] = field(default_factory=list[Unchanged])  # what the effects were decided from

    def save(self, *aggregates: OrgAggregate) -> None:
        for agg in aggregates:
            if agg not in self.aggregates:
                self.aggregates.append(agg)

    def append(self, stream: StreamAppend) -> None:
        self.streams.append(stream)

    def all_streams(self) -> tuple[StreamAppend, ...]:
        agg_streams = tuple(
            StreamAppend(
                stream_type=type(a).TOPIC,
                stream_id=a.id,
                expected_version=a.version - len(a.pending_events),
                events=tuple(NewEvent.of(e) for e in a.pending_events),
                access_object=a.access_object(),
            )
            for a in self.aggregates
            if a.pending_events
        )
        return agg_streams + tuple(self.streams)


class Reaction(LogFollower[ReactionTx]):
    """Consumes events and produces commands. ``handle(tx, [event])`` is called
    with one event at a time; it records its effects on ``tx``."""

    kind: ClassVar[FollowerKind] = "reaction"
    on_failure: FailurePolicy = "park"
    module: str = ""  # the namespace the reaction acts for; default: name's prefix

    @property
    def actor(self) -> str:
        return f"org|reaction:{self.name}"

    def context_for(self, event: StoredEvent) -> AppendContext:
        return AppendContext(
            actor=self.actor,
            module=self.module or self.name.split(".", 1)[0],
            app="org",
            correlation_id=event.correlation_id,
            causation_id=event.event_id,
        )


FollowerStatus = Literal["running", "halted", "rebuilding"]


@dataclass(frozen=True)
class DeadLetter:
    id: int
    follower: str
    position: int
    event_id: str
    error: str
    traceback: str
    attempts: int
    first_failed_at: datetime
    last_failed_at: datetime
    state: str
    resolved_by: str | None
    resolved_at: datetime | None


@dataclass
class _State:
    follower: LogFollower[Any]
    known: int = 0  # every event <= known has been handled (or does not match)
    status: FollowerStatus = "running"
    attempts: int = 0
    last_error: str | None = None
    single_step: bool = False
    not_before: float = 0.0
    busy: bool = False
    failing_position: int | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime) -> datetime:
    """SQLite returns naive datetimes: they are UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _status_of(st: _State) -> FollowerStatus:
    """Read a status another thread may change (no type narrowing across calls)."""
    return st.status


def _link(traceparent: str | None) -> Link | None:
    if not traceparent:
        return None
    ctx = trace.get_current_span(_propagator.extract({"traceparent": traceparent})).get_span_context()
    return Link(ctx) if ctx.is_valid else None


class FollowerScheduler:
    """Runs every follower of one org process (event-store.md, "Scheduling")."""

    def __init__(
        self,
        store: EventStore,
        followers_: Iterable[LogFollower[Any]] = (),
        *,
        max_workers: int = 8,
        backoff_base: float = 1.0,
        backoff_max: float = 60.0,
    ):
        self.store = store
        self.backoff_base = backoff_base
        self.backoff_max = backoff_max
        self.max_workers = max(1, min(8, max_workers))
        self._states: dict[str, _State] = {}
        self._advanced = threading.Condition()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._pool: ThreadPoolExecutor | None = None
        self._is_setup = False
        self.on_advance: list[Callable[[str, int], None]] = []
        for f in followers_:
            self.add(f)
        _meter.create_observable_gauge("tgzr.follower.lag", callbacks=[self._observe_lag])
        _meter.create_observable_gauge("tgzr.follower.halted", callbacks=[self._observe_halted])
        _meter.create_observable_gauge("tgzr.follower.dead_letters", callbacks=[self._observe_dead_letters])

    # -- registration -----------------------------------------------------

    def add(self, follower: LogFollower[Any]) -> None:
        if follower.name in self._states:
            raise EventStoreError(f"two followers are named {follower.name!r}")
        self._states[follower.name] = _State(follower)

    @property
    def names(self) -> list[str]:
        return list(self._states)

    def get(self, name: str) -> LogFollower[Any]:
        return self._state(name).follower

    def _state(self, name: str) -> _State:
        try:
            return self._states[name]
        except KeyError:
            raise UnknownFollower(f"no follower named {name!r}") from None

    def setup(self) -> None:
        """Create missing checkpoint rows and load positions and statuses."""
        with self.store.engine.begin() as conn:
            for st in self._states.values():
                f = st.follower
                if f.persistent:
                    self.store.ensure_follower(f.name, f.kind, conn)
            rows = {r.name: r for r in conn.execute(select(followers)).all()}
        for st in self._states.values():
            f = st.follower
            row = rows.get(f.name)
            if f.persistent and row is not None:
                st.known = int(row.position)
                st.status = row.status
                st.attempts = int(row.attempts)
                st.last_error = row.last_error
            elif not f.persistent:
                st.known = f.start_position(self.store)
        self._is_setup = True

    def _ensure_setup(self) -> None:
        if not self._is_setup:
            self.setup()

    # -- running ----------------------------------------------------------

    def start(self) -> None:
        self.setup()
        self._stop.clear()
        self._pool = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="tgzr-follow")
        self._thread = threading.Thread(target=self._loop, name="tgzr-followers", daemon=True)
        self._thread.start()

    def request_stop(self) -> None:
        self._stop.set()
        self.store.notifier.poke()

    def stop(self) -> None:
        self.request_stop()
        if self._thread is not None:
            self._thread.join(timeout=10)
            self._thread = None
        if self._pool is not None:
            self._pool.shutdown(wait=True, cancel_futures=True)
            self._pool = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _eligible(self, st: _State, head: int, now: float) -> bool:
        # A rebuilding follower runs once more after its last batch: the empty
        # read is what marks the rebuild finished (_caught_up).
        return (
            not st.busy
            and st.status != "halted"
            and now >= st.not_before
            and (st.known < head or st.single_step or st.status == "rebuilding")
        )

    def _loop(self) -> None:
        notifier = self.store.notifier
        next_poll = time.monotonic()
        while not self._stop.is_set():
            gen = notifier.generation
            now = time.monotonic()
            if now >= next_poll:
                try:
                    notifier.refresh()  # writes from other processes (SQLite)
                except Exception:
                    log.debug("followers: MAX(position) failed", exc_info=True)
                next_poll = now + notifier.poll_interval
            head = notifier.known
            for st in self._states.values():
                if self._eligible(st, head, now) and self._pool is not None:
                    st.busy = True
                    self._pool.submit(self._work_async, st)
            retry_in = [st.not_before - now for st in self._states.values() if st.not_before > now]
            timeout = min([next_poll - now, *retry_in]) if retry_in else next_poll - now
            notifier.wait_signal(gen, max(0.01, timeout))

    def _work_async(self, st: _State) -> None:
        try:
            self._work(st)
        finally:
            st.busy = False
            self.store.notifier.poke()

    def run_until_idle(self, timeout: float = 30.0) -> bool:
        """Process every follower in this thread until all are caught up (tests,
        CLI). Waits out retry backoffs. Returns False on timeout."""
        self._ensure_setup()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            head = self.store.max_position()
            self.store.notifier.published(head)
            if self.running:
                # The background scheduler does the work: wait until every
                # follower that can move has reached a head that stays put
                # (reactions may append while we wait).
                active = [st for st in self._states.values() if st.status != "halted"]
                waiting_retry = any(st.not_before > time.monotonic() for st in active)
                if not waiting_retry and all(st.known >= head and not st.busy for st in active):
                    if self.store.max_position() == head:
                        return True
                    continue
                with self._advanced:
                    self._advanced.wait(0.05)
                continue
            did = False
            now = time.monotonic()
            for st in self._states.values():
                if self._eligible(st, head, now):
                    did = self._work(st) or did
            if did:
                continue
            pending = [st.not_before for st in self._states.values() if st.status != "halted" and st.not_before > now]
            behind = [st for st in self._states.values() if st.status != "halted" and st.known < head]
            if not behind:
                return True
            if pending:
                time.sleep(max(0.0, min(min(pending) - time.monotonic(), deadline - time.monotonic())))
            else:
                return True
        return False

    catch_up = run_until_idle

    # -- one unit of work ---------------------------------------------------

    def _position(self, st: _State) -> int:
        if st.follower.persistent:
            return self.store.follower_position(st.follower.name)
        return st.known

    def _work(self, st: _State) -> bool:
        """Process the follower's next batch. Returns True if it handled events."""
        f = st.follower
        with st.lock:
            if st.status == "halted":
                return False
            head = self.store.notifier.known
            start = self._position(st)
            st.known = max(st.known, start) if not f.persistent else start
            limit = 1 if st.single_step else f.batch_size
            events = self.store.read(after=start, limit=limit, filter=f.filter)
            if not events:
                self._caught_up(st, start, head)
                return False
            try:
                self._process(st, start, events)
            except ConcurrencyError:
                # Another runner moved the checkpoint (or a rebuild): reload and go on.
                log.info("follower %s: checkpoint moved under us; reloading", f.name)
                return True
            except Exception as exc:
                self._failed(st, events, exc)
                return True
            if st.attempts or st.single_step:
                st.attempts = 0
                st.single_step = False
                st.failing_position = None
                st.last_error = None
                self._save_status(st)
            return True

    def _caught_up(self, st: _State, start: int, head: int) -> None:
        f = st.follower
        if head > st.known:
            st.known = head
        if f.persistent and head - start >= _PERSIST_SKIP:
            with self.store.engine.begin() as conn:
                conn.execute(
                    update(followers)
                    .where(followers.c.name == f.name, followers.c.position == start)
                    .values(position=head, updated_at=_now())
                )
        if st.status == "rebuilding":
            st.status = "running"
            self._save_status(st)
        self._notify_advance(f.name, st.known)

    def _process(self, st: _State, start: int, events: Sequence[StoredEvent]) -> None:
        f = st.follower
        links = [link for link in (_link(e.traceparent) for e in events) if link is not None]
        with _tracer.start_as_current_span(f"tgzr.follow {f.name}", links=links) as span:
            span.set_attribute("tgzr.follower", f.name)
            span.set_attribute("tgzr.follower.kind", f.kind)
            span.set_attribute("tgzr.events", len(events))
            if isinstance(f, Reaction):
                position = start
                for ev in events:
                    self._react(f, position, ev)
                    position = ev.position
            else:
                last = events[-1].position
                with self.store.engine.begin() as conn:
                    f.handle(conn, events)
                    if f.persistent:
                        res = conn.execute(
                            update(followers)
                            .where(followers.c.name == f.name, followers.c.position == start)
                            .values(position=last, updated_at=_now())
                        )
                        if res.rowcount != 1:
                            raise ConcurrencyError(f.name)
        st.known = events[-1].position
        self._notify_advance(f.name, st.known)

    def _react(self, f: Reaction, position: int, ev: StoredEvent, retries: int = 5) -> None:
        for attempt in range(retries):
            tx = ReactionTx(ev, f.context_for(ev))
            f.handle(tx, [ev])
            try:
                self.store.append(
                    AppendBatch(
                        tx.all_streams(),
                        tx.context,
                        tracking=Tracking(f.name, position, ev.position),
                        unchanged=tuple(tx.unchanged),
                    )
                )
                return
            except ConcurrencyError:
                if self.store.follower_position(f.name) >= ev.position:
                    return  # already processed by another runner
                if attempt == retries - 1:
                    # Not a moved checkpoint: the handler's commands conflict every
                    # time. Fail the event (backoff, then park) instead of letting
                    # _work treat it as a reload and spin on it forever.
                    raise EventStoreError(
                        f"reaction {f.name!r}: the commands for position {ev.position} conflicted "
                        f"{retries} times (an aggregate's expected version is wrong)"
                    ) from None
                # an aggregate, or what the handler read, changed concurrently: run the handler again

    def _failed(self, st: _State, events: Sequence[StoredEvent], exc: Exception) -> None:
        f = st.follower
        if len(events) > 1 and not st.single_step:
            st.single_step = True  # retry event by event, no attempt counted
            return
        ev = events[0]
        if st.failing_position != ev.position:
            st.failing_position = ev.position
            st.attempts = 0
        st.attempts += 1
        st.last_error = f"{type(exc).__name__}: {exc}"
        tb = "".join(traceback.format_exception(exc))
        log.warning(
            "follower %s failed on position %s (attempt %s/%s): %s",
            f.name,
            ev.position,
            st.attempts,
            f.max_attempts,
            st.last_error,
        )
        if st.attempts < f.max_attempts:
            delay = min(self.backoff_base * (2 ** (st.attempts - 1)), self.backoff_max)
            st.not_before = time.monotonic() + delay
            self._save_status(st)
            return
        if f.on_failure == "park":
            self._park(st, ev, tb, state="parked")
            log.error("follower %s parked position %s in dead_letters", f.name, ev.position)
        else:
            st.status = "halted"
            self._save_status(st)
            log.error("follower %s halted on position %s: %s", f.name, ev.position, st.last_error)

    def _park(self, st: _State, ev: StoredEvent, tb: str, state: str, by: str | None = None) -> int:
        """Record ``ev`` in dead_letters and move the checkpoint past it."""
        f = st.follower
        now = _now()
        start = self._position(st)
        with self.store.engine.begin() as conn:
            dl_id = conn.execute(
                insert(dead_letters)
                .values(
                    follower=f.name,
                    position=ev.position,
                    event_id=ev.event_id,
                    error=st.last_error or "",
                    traceback=tb,
                    attempts=st.attempts,
                    first_failed_at=now,
                    last_failed_at=now,
                    state=state,
                    resolved_by=by,
                    resolved_at=now if by else None,
                )
                .returning(dead_letters.c.id)
            ).scalar_one()
            if f.persistent:
                conn.execute(
                    update(followers)
                    .where(followers.c.name == f.name, followers.c.position == start)
                    .values(position=ev.position, status="running", attempts=0, last_error=None, updated_at=now)
                )
        st.known = max(st.known, ev.position)
        st.status = "running"
        st.attempts = 0
        st.single_step = False
        st.failing_position = None
        st.not_before = 0.0
        st.last_error = None
        self._notify_advance(f.name, st.known)
        return int(dl_id)

    def _save_status(self, st: _State) -> None:
        f = st.follower
        if not f.persistent:
            return
        with self.store.engine.begin() as conn:
            conn.execute(
                update(followers)
                .where(followers.c.name == f.name)
                .values(status=st.status, attempts=st.attempts, last_error=st.last_error, updated_at=_now())
            )

    def _notify_advance(self, name: str, position: int) -> None:
        with self._advanced:
            self._advanced.notify_all()
        for listener in self.on_advance:
            try:
                listener(name, position)
            except Exception:
                log.exception("follower %s: on_advance listener failed", name)

    # -- read-your-writes (D17) -------------------------------------------------

    def wait_for(self, name: str, position: int, timeout: float = 2.0) -> bool:
        """Block until follower ``name`` has handled the log up to ``position``."""
        st = self._state(name)
        self._ensure_setup()
        deadline = time.monotonic() + timeout
        while True:
            if st.known >= position:
                return True
            if st.follower.persistent:
                db_pos = self.store.follower_position(name)
                if db_pos >= position:
                    st.known = max(st.known, db_pos)
                    return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            if not self.running:
                # Nobody runs the followers in this process: do the work here.
                self.store.notifier.published(self.store.max_position())
                self._work(st)
                if st.known >= position:
                    return True
            with self._advanced:
                self._advanced.wait(min(remaining, 0.1))

    def is_rebuilding(self, name: str) -> bool:
        return self._state(name).status == "rebuilding"

    def known_position(self, name: str) -> int | None:
        """The log position follower ``name`` has handled, as this process knows it without a
        query, while the scheduler runs here and the follower is running. ``None`` otherwise
        (not started in this process, halted, rebuilding): read the database instead.
        Another process's runner (the CLI) moving the follower shows here once this
        scheduler's notifier wakes it (at once on PostgreSQL, within a poll on SQLite)."""
        if self._thread is None:
            return None
        st = self._states.get(name)
        if st is None or _status_of(st) != "running":
            return None
        return st.known

    # -- status and admin actions --------------------------------------------------

    def status(self) -> dict[str, dict[str, Any]]:
        head = self.store.notifier.known
        out: dict[str, dict[str, Any]] = {}
        for name, st in self._states.items():
            out[name] = {
                "kind": st.follower.kind,
                "position": st.known,
                "lag": max(0, head - st.known),
                "status": st.status,
                "attempts": st.attempts,
                "last_error": st.last_error,
            }
        return out

    def dead_letters(self, state: str | None = "parked", follower: str | None = None) -> list[DeadLetter]:
        stmt = select(dead_letters).order_by(dead_letters.c.id)
        if state:
            stmt = stmt.where(dead_letters.c.state == state)
        if follower:
            stmt = stmt.where(dead_letters.c.follower == follower)
        with self.store.engine.connect() as conn:
            rows = conn.execute(stmt).mappings().all()
        return [
            DeadLetter(
                id=int(row["id"]),
                follower=str(row["follower"]),
                position=int(row["position"]),
                event_id=str(row["event_id"]),
                error=str(row["error"]),
                traceback=str(row["traceback"]),
                attempts=int(row["attempts"]),
                first_failed_at=_aware(row["first_failed_at"]),
                last_failed_at=_aware(row["last_failed_at"]),
                state=str(row["state"]),
                resolved_by=row["resolved_by"],
                resolved_at=_aware(row["resolved_at"]) if row["resolved_at"] is not None else None,
            )
            for row in rows
        ]

    def dead_letter_count(self) -> int:
        with self.store.engine.connect() as conn:
            return int(
                conn.execute(
                    select(func.count()).select_from(dead_letters).where(dead_letters.c.state == "parked")
                ).scalar_one()
            )

    def _event_at(self, position: int) -> StoredEvent:
        found = self.store.read(after=position - 1, limit=1)
        if not found or found[0].position != position:
            raise EventStoreError(f"no event at position {position}")
        return found[0]

    def skip(self, name: str, by: str = "admin") -> int:
        """Park the event a halted follower is stuck on and resume it.
        Returns the dead letter id."""
        st = self._state(name)
        with st.lock:
            if st.status != "halted":
                raise EventStoreError(f"follower {name!r} is {st.status}, not halted: nothing to skip")
            start = self._position(st)
            nxt = self.store.read(after=start, limit=1, filter=st.follower.filter)
            if not nxt:
                st.status = "running"
                self._save_status(st)
                raise EventStoreError(f"follower {name!r} has no event to skip after position {start}")
            dl = self._park(st, nxt[0], "skipped by an admin", state="skipped", by=by)
        self.store.notifier.poke()
        return dl

    def resume(self, name: str) -> None:
        """Let a halted follower try again (after a fix was deployed)."""
        st = self._state(name)
        with st.lock:
            st.status = "running"
            st.attempts = 0
            st.not_before = 0.0
            self._save_status(st)
        self.store.notifier.poke()

    def retry(self, dead_letter_id: int, by: str = "admin") -> None:
        """Re-run a parked event. A reaction's commands are appended with the
        idempotency key ``dl:<id>``, so a double retry is harmless."""
        with self.store.engine.connect() as conn:
            row = conn.execute(select(dead_letters).where(dead_letters.c.id == dead_letter_id)).mappings().first()
        if row is None:
            raise EventStoreError(f"no dead letter {dead_letter_id}")
        if row["state"] == "resolved":
            return
        st = self._state(str(row["follower"]))
        f = st.follower
        ev = self._event_at(int(row["position"]))
        if isinstance(f, Reaction):
            tx = ReactionTx(ev, f.context_for(ev))
            f.handle(tx, [ev])
            key = f"dl:{dead_letter_id}"
            self.store.append(
                AppendBatch(
                    tx.all_streams(),
                    tx.context,
                    idempotency=Idempotency(f.actor, key, key),
                    unchanged=tuple(tx.unchanged),
                )
            )
        else:
            with self.store.engine.begin() as conn:
                f.handle(conn, [ev])
        self.resolve(dead_letter_id, by=by)

    def resolve(self, dead_letter_id: int, by: str = "admin") -> None:
        """Mark a dead letter as handled (by hand, or after a retry)."""
        with self.store.engine.begin() as conn:
            res = conn.execute(
                update(dead_letters)
                .where(dead_letters.c.id == dead_letter_id)
                .values(state="resolved", resolved_by=by, resolved_at=_now())
            )
        if res.rowcount != 1:
            raise EventStoreError(f"no dead letter {dead_letter_id}")

    def rebuild(self, name: str, wait: bool = True, timeout: float = 600.0) -> None:
        """Empty a projection's tables, set its position to 0 and replay (D14)."""
        st = self._state(name)
        f = st.follower
        if not isinstance(f, Projection):
            raise EventStoreError(f"{name!r} is a {f.kind}: only projections can be rebuilt")
        self._ensure_setup()
        with st.lock:
            with self.store.engine.begin() as conn:
                f.reset(conn)
                conn.execute(
                    update(followers)
                    .where(followers.c.name == name)
                    .values(position=0, status="rebuilding", attempts=0, last_error=None, updated_at=_now())
                )
            st.known = 0
            st.status = "rebuilding"
            st.attempts = 0
            st.single_step = False
            st.not_before = 0.0
        self.store.notifier.poke()
        if not wait:
            return
        deadline = time.monotonic() + timeout
        while _status_of(st) == "rebuilding" and time.monotonic() < deadline:
            if self.running:
                with self._advanced:
                    self._advanced.wait(0.1)
            else:
                self.store.notifier.published(self.store.max_position())
                self._work(st)
                if _status_of(st) == "halted":
                    break
        if _status_of(st) != "running":
            raise EventStoreError(f"rebuild of {name!r} did not finish: status {st.status} ({st.last_error})")

    # -- metrics ---------------------------------------------------------------

    def _observe_lag(self, _options: Any) -> Iterable[metrics.Observation]:
        head = self.store.notifier.known
        return [metrics.Observation(max(0, head - st.known), {"follower": n}) for n, st in self._states.items()]

    def _observe_halted(self, _options: Any) -> Iterable[metrics.Observation]:
        return [metrics.Observation(sum(st.status == "halted" for st in self._states.values()))]

    def _observe_dead_letters(self, _options: Any) -> Iterable[metrics.Observation]:
        try:
            return [metrics.Observation(self.dead_letter_count())]
        except Exception:
            return []
