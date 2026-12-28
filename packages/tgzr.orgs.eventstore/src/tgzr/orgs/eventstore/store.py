"""The event store (event-store.md): one append-only log per org database.

``append`` runs in one transaction:

1. serialize appends (PostgreSQL advisory lock; SQLite ``BEGIN IMMEDIATE``
   from :func:`~tgzr.orgs.eventstore.engine.make_engine`), so positions become
   visible in order and a reader of ``after=N`` never skips a later commit;
2. idempotency: a replay returns the stored result, a reused key is refused;
3. tracking: compare-and-set of a follower's checkpoint (exactly-once reactions);
4. encrypt personal fields;
5. insert the events (optimistic concurrency per stream);
6. record the idempotency row;
7. ``NOTIFY tgzr_events`` on PostgreSQL (delivered at commit).

Every read filter runs in SQL before ``LIMIT``.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar

from opentelemetry import metrics, propagate, trace
from sqlalchemy import Connection, Engine, RowMapping, Select, delete, func, insert, select, text, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import IntegrityError
from tgzr.orgs.contract import DomainEvent, StoredEvent, upcast

from .aggregate import OrgAggregate, event_class
from .crypto import SqlKeyStore, decrypt_value, encrypt_value, is_marker
from .errors import AggregateNotFound, ConcurrencyError, EventStoreError, IdempotencyKeyReused, LogChanged
from .notify import CHANNEL, Notifier, PgListener
from .schema import events, followers, idempotency
from .types import (
    AppendBatch,
    AppendContext,
    AppendResult,
    EventFilter,
    Idempotency,
    NewEvent,
    StreamAppend,
    Tracking,
    Unchanged,
    new_id,
)

__all__ = ["APPEND_LOCK", "EventStore"]

log = logging.getLogger(__name__)
_tracer = trace.get_tracer("tgzr.orgs.eventstore")
_meter = metrics.get_meter("tgzr.orgs.eventstore")
_append_duration = _meter.create_histogram("tgzr.append.duration", unit="s", description="Append transaction time")
_append_events = _meter.create_counter("tgzr.append.events", description="Events appended")
_idem_replays = _meter.create_counter("tgzr.idempotency.replays", description="Idempotent replays answered")

# pg_advisory_xact_lock key serializing appends ("tgzr" in ASCII).
APPEND_LOCK = 0x74677A72

A = TypeVar("A", bound=OrgAggregate)


def _utc(value: datetime) -> datetime:
    """The same instant in UTC. PostgreSQL returns ``timestamptz`` in the session's time zone
    (the server's local one by default); SQLite gives naive UTC values."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _current_traceparent() -> str | None:
    carrier: dict[str, str] = {}
    propagate.inject(carrier)
    return carrier.get("traceparent")


class EventStore:
    """The org's event log over one SQLAlchemy engine (shared with projections).

    ``keystore`` is needed as soon as an event has personal fields.
    ``listen`` starts the PostgreSQL ``LISTEN`` thread (set False in tools).
    """

    def __init__(
        self,
        engine: Engine,
        *,
        keystore: SqlKeyStore | None = None,
        poll_interval: float = 1.0,
        listen: bool = True,
    ):
        backend = engine.dialect.name
        if backend not in ("sqlite", "postgresql"):
            raise EventStoreError(f"unsupported database {backend!r}: use SQLite or PostgreSQL (D5)")
        self.engine = engine
        self.keystore = keystore
        self.is_postgres = backend == "postgresql"
        self.notifier = Notifier(self.max_position, poll_interval=poll_interval)
        self._listener: PgListener | None = None
        if self.is_postgres and listen:
            self._listener = PgListener(engine, self.notifier)
        try:
            self.notifier.published(self.max_position())
        except Exception:  # tables not created yet (init, tests): known stays 0
            log.debug("event store: no events table yet", exc_info=True)

    # ------------------------------------------------------------------
    # writing
    # ------------------------------------------------------------------

    def append(self, batch: AppendBatch) -> AppendResult:
        start = time.perf_counter()
        n_events = sum(len(s.events) for s in batch.streams)
        with _tracer.start_as_current_span("tgzr.append") as span:
            span.set_attribute("tgzr.append.events", n_events)
            span.set_attribute("tgzr.module", batch.context.module)
            traceparent = batch.context.traceparent or _current_traceparent()
            try:
                with self.engine.begin() as conn:
                    result = self._append_tx(conn, batch, traceparent)
            except IntegrityError as exc:
                raise ConcurrencyError(
                    f"a stream changed concurrently ({exc.orig}); reload the aggregate and retry"
                ) from exc
            if result.replayed:
                span.set_attribute("tgzr.append.replayed", True)
                _idem_replays.add(1)
            elif result.last_position is not None:
                span.set_attribute("tgzr.append.first_position", result.first_position or 0)
                span.set_attribute("tgzr.append.last_position", result.last_position)
                self.notifier.published(result.last_position)
                _append_events.add(n_events, {"module": batch.context.module})
        _append_duration.record(time.perf_counter() - start)
        return result

    def _append_tx(self, conn: Connection, batch: AppendBatch, traceparent: str | None) -> AppendResult:
        if self.is_postgres:
            conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": APPEND_LOCK})
        ctx = batch.context

        if batch.idempotency is not None:
            replay = self._check_idempotency(conn, batch.idempotency)
            if replay is not None:
                return replay

        if batch.tracking is not None:
            self._move_tracking(conn, batch.tracking)

        if batch.unchanged is not None:
            stmt = select(events.c.position).where(events.c.position > batch.unchanged.position)
            newer = conn.execute(self._filtered(stmt, batch.unchanged.filter).limit(1)).first()
            if newer is not None:
                raise LogChanged(f"the log changed after position {batch.unchanged.position}; decide again")

        rows: list[dict[str, Any]] = []
        now = datetime.now(UTC)
        keys: dict[str, bytes] = {}
        for stream in batch.streams:
            if not stream.events:
                continue
            current = conn.execute(
                select(func.max(events.c.stream_version)).where(
                    events.c.stream_type == stream.stream_type, events.c.stream_id == stream.stream_id
                )
            ).scalar_one_or_none()
            if (current or 0) != stream.expected_version:
                raise ConcurrencyError(
                    f"{stream.stream_type} {stream.stream_id} is at version {current or 0}, "
                    f"not {stream.expected_version}; reload it and retry"
                )
            for i, ne in enumerate(stream.events, start=1):
                rows.append(
                    {
                        "event_id": ne.event_id or new_id(),
                        "stream_type": stream.stream_type,
                        "stream_id": stream.stream_id,
                        "stream_version": stream.expected_version + i,
                        "event_type": ne.event_cls.TOPIC,
                        "schema_version": ne.event_cls.class_version,
                        "occurred_at": _utc(ne.occurred_at) if ne.occurred_at else now,
                        "actor": ctx.actor,
                        "app": ctx.app,
                        "module": ctx.module,
                        "command_id": ctx.command_id,
                        "correlation_id": ctx.effective_correlation_id,
                        "causation_id": ctx.causation_id,
                        "access_object": stream.access_object,
                        "traceparent": traceparent,
                        "data": self._encrypt(conn, ne, stream.stream_id, keys),
                        "metadata": dict(ctx.metadata),
                    }
                )

        first = last = None
        event_ids: tuple[str, ...] = ()
        if rows:
            stmt = insert(events).returning(events.c.position, sort_by_parameter_order=True)
            positions = [int(p) for p in conn.execute(stmt, rows).scalars().all()]
            first, last = positions[0], positions[-1]
            event_ids = tuple(str(r["event_id"]) for r in rows)
            if self.is_postgres:
                conn.execute(text("SELECT pg_notify(:c, :p)"), {"c": CHANNEL, "p": str(last)})

        result = AppendResult(
            ctx.command_id, first, last, event_ids, False, dict(batch.idempotency.response) if batch.idempotency else {}
        )
        if batch.idempotency is not None:
            conn.execute(
                insert(idempotency).values(
                    principal=batch.idempotency.principal,
                    key=batch.idempotency.key,
                    request_hash=batch.idempotency.request_hash,
                    command_id=ctx.command_id,
                    response={
                        "first_position": first,
                        "last_position": last,
                        "event_ids": list(event_ids),
                        "response": dict(batch.idempotency.response),
                    },
                    position=last,
                    created_at=now,
                )
            )
        return result

    def check_idempotency(self, idem: Idempotency) -> AppendResult | None:
        """The stored result of an earlier request with this key, or None.

        Raises :class:`IdempotencyKeyReused` for the same key with another
        request. Command handlers call it before running, so a replay answers
        the original result even when the aggregate has changed since (V3-D7);
        ``append`` checks again in its transaction, which closes the race.
        """
        with self.engine.connect() as conn:
            return self._check_idempotency(conn, idem)

    def _check_idempotency(self, conn: Connection, idem: Idempotency) -> AppendResult | None:
        row = conn.execute(
            select(idempotency.c.request_hash, idempotency.c.command_id, idempotency.c.response).where(
                idempotency.c.principal == idem.principal, idempotency.c.key == idem.key
            )
        ).first()
        if row is None:
            return None
        if row.request_hash != idem.request_hash:
            raise IdempotencyKeyReused(idem.principal, idem.key)
        stored: dict[str, Any] = dict(row.response)
        return AppendResult(
            command_id=str(row.command_id),
            first_position=stored.get("first_position"),
            last_position=stored.get("last_position"),
            event_ids=tuple(stored.get("event_ids", ())),
            replayed=True,
            response=dict(stored.get("response") or {}),
        )

    def _move_tracking(self, conn: Connection, tracking: Tracking) -> None:
        res = conn.execute(
            update(followers)
            .where(followers.c.name == tracking.follower, followers.c.position == tracking.from_position)
            .values(position=tracking.to_position, updated_at=datetime.now(UTC))
        )
        if res.rowcount != 1:
            raise ConcurrencyError(
                f"follower {tracking.follower!r} is not at position {tracking.from_position} "
                "(processed by another runner, or not registered)"
            )

    def _encrypt(self, conn: Connection, ne: NewEvent, stream_id: str, keys: dict[str, bytes]) -> dict[str, Any]:
        data = dict(ne.data)
        fields = [f for f in ne.event_cls.PERSONAL_FIELDS if data.get(f) is not None]
        if not fields:
            return data
        if self.keystore is None:
            raise EventStoreError(
                f"{ne.event_cls.TOPIC} has personal fields: the store needs a key store (set the org's master key)"
            )
        subject = ne.event_cls.subject_of(data, stream_id)
        key = keys.get(subject)
        if key is None:
            key = keys[subject] = self.keystore.get_or_create(subject, conn)
        for f in fields:
            data[f] = encrypt_value(key, subject, data[f])
        return data

    def append_aggregates(
        self,
        *aggregates: OrgAggregate,
        context: AppendContext,
        idempotency: Idempotency | None = None,
        tracking: Tracking | None = None,
        unchanged: Unchanged | None = None,
    ) -> AppendResult:
        """Append the pending events of ``aggregates`` atomically (V2's ``save``)."""
        streams = tuple(
            StreamAppend(
                stream_type=type(agg).TOPIC,
                stream_id=agg.id,
                expected_version=agg.version - len(agg.pending_events),
                events=tuple(NewEvent.of(e) for e in agg.pending_events),
                access_object=agg.access_object(),
            )
            for agg in aggregates
            if agg.pending_events
        )
        result = self.append(AppendBatch(streams, context, idempotency, tracking, unchanged))
        for agg in aggregates:
            agg._mark_saved()  # pyright: ignore[reportPrivateUsage]
        return result

    # ------------------------------------------------------------------
    # reading
    # ------------------------------------------------------------------

    @staticmethod
    def _filtered(stmt: Select[Any], flt: EventFilter | None) -> Select[Any]:
        if flt is None:
            return stmt
        if flt.event_types:
            stmt = stmt.where(events.c.event_type.in_(sorted(flt.event_types)))
        if flt.stream_types:
            stmt = stmt.where(events.c.stream_type.in_(sorted(flt.stream_types)))
        if flt.stream_ids:
            stmt = stmt.where(events.c.stream_id.in_(sorted(flt.stream_ids)))
        if flt.access_objects:
            stmt = stmt.where(events.c.access_object.in_(sorted(flt.access_objects)))
        if flt.correlation_id:
            stmt = stmt.where(events.c.correlation_id == flt.correlation_id)
        return stmt

    def read(
        self,
        after: int = 0,
        limit: int = 100,
        filter: EventFilter | None = None,  # noqa: A002 - the spec's name
        *,
        conn: Connection | None = None,
    ) -> list[StoredEvent]:
        """Events with position > ``after`` matching ``filter``, in position order."""
        stmt = self._filtered(select(events).where(events.c.position > after), filter)
        stmt = stmt.order_by(events.c.position).limit(limit)
        if conn is not None:
            rows = conn.execute(stmt).mappings().all()
            return self._to_stored(rows, conn)
        with self.engine.connect() as own:
            rows = own.execute(stmt).mappings().all()
            return self._to_stored(rows, own)

    def _to_stored(self, rows: Sequence[RowMapping], conn: Connection) -> list[StoredEvent]:
        upcast_rows: list[tuple[RowMapping, dict[str, Any], int]] = []
        subjects: set[str] = set()
        for row in rows:
            data: dict[str, Any] = dict(row["data"])
            version = int(row["schema_version"])
            cls = event_class(str(row["event_type"]))
            if cls is not None and version < cls.class_version:
                data = upcast(cls, data, version)  # personal values are still markers here
                version = cls.class_version
            for value in data.values():
                if is_marker(value):
                    subjects.add(str(value["s"]))
            upcast_rows.append((row, data, version))
        keys = self.keystore.get_many(subjects, conn) if (subjects and self.keystore) else {}
        out: list[StoredEvent] = []
        for row, data, version in upcast_rows:
            for k, value in list(data.items()):
                if is_marker(value):
                    data[k] = decrypt_value(keys.get(str(value["s"])), value)
            out.append(
                StoredEvent(
                    position=int(row["position"]),
                    event_id=str(row["event_id"]),
                    stream_type=str(row["stream_type"]),
                    stream_id=str(row["stream_id"]),
                    stream_version=int(row["stream_version"]),
                    event_type=str(row["event_type"]),
                    schema_version=version,
                    occurred_at=_utc(row["occurred_at"]),
                    actor=str(row["actor"]),
                    app=str(row["app"] or ""),
                    module=str(row["module"]),
                    command_id=row["command_id"],
                    correlation_id=row["correlation_id"],
                    causation_id=row["causation_id"],
                    access_object=str(row["access_object"]),
                    traceparent=row["traceparent"],
                    data=data,
                )
            )
        return out

    def iter_events(
        self,
        after: int = 0,
        filter: EventFilter | None = None,
        page: int = 500,  # noqa: A002
    ) -> Iterable[StoredEvent]:
        """Every matching event after ``after``, paging through the log."""
        while True:
            batch = self.read(after=after, limit=page, filter=filter)
            yield from batch
            if len(batch) < page:
                return
            after = batch[-1].position

    def load_stream(self, stream_type: str, stream_id: str) -> list[StoredEvent]:
        return list(self.iter_events(filter=EventFilter.of(stream_types=[stream_type], stream_ids=[stream_id])))

    def load(self, aggregate_cls: type[A], aggregate_id: str) -> A:
        """Rebuild an aggregate from its stream."""
        stream = self.load_stream(aggregate_cls.TOPIC, str(aggregate_id))
        if not stream:
            raise AggregateNotFound(f"no {aggregate_cls.TOPIC} with id {aggregate_id}")
        replay: list[tuple[type[DomainEvent], dict[str, Any]]] = []
        for ev in stream:
            cls = event_class(ev.event_type)
            if cls is None:
                raise EventStoreError(f"{ev.event_type} is not a loaded event class; is its module installed?")
            replay.append((cls, ev.data))
        return aggregate_cls._replay(str(aggregate_id), replay)  # pyright: ignore[reportPrivateUsage]

    def stream_version(self, stream_type: str, stream_id: str) -> int:
        with self.engine.connect() as conn:
            v = conn.execute(
                select(func.max(events.c.stream_version)).where(
                    events.c.stream_type == stream_type, events.c.stream_id == stream_id
                )
            ).scalar_one_or_none()
        return int(v or 0)

    def max_position(self) -> int:
        with self.engine.connect() as conn:
            pos = conn.execute(select(func.max(events.c.position))).scalar_one_or_none()
        return int(pos or 0)

    def wait_for_new(self, after: int, timeout: float) -> bool:
        """Block until the log holds an event with position > ``after``."""
        return self.notifier.wait(after, timeout)

    # ------------------------------------------------------------------
    # followers' checkpoints
    # ------------------------------------------------------------------

    def ensure_follower(self, name: str, kind: str, conn: Connection | None = None) -> None:
        """Register a follower's checkpoint row (position 0) if missing."""
        values = {
            "name": name,
            "kind": kind,
            "position": 0,
            "status": "running",
            "attempts": 0,
            "updated_at": datetime.now(UTC),
        }
        if conn is None:
            with self.engine.begin() as own:
                self.ensure_follower(name, kind, own)
            return
        ins: Any
        if conn.dialect.name == "postgresql":
            ins = postgresql.insert(followers).values(**values).on_conflict_do_nothing()
        else:
            ins = sqlite.insert(followers).values(**values).on_conflict_do_nothing()
        conn.execute(ins)

    def follower_position(self, name: str) -> int:
        with self.engine.connect() as conn:
            pos = conn.execute(select(followers.c.position).where(followers.c.name == name)).scalar_one_or_none()
        return int(pos or 0)

    # Compatibility with the V2 interface (``tracking_position``).
    tracking_position = follower_position

    # ------------------------------------------------------------------
    # maintenance
    # ------------------------------------------------------------------

    def prune_idempotency(self, retention: timedelta) -> int:
        """Delete idempotency rows older than ``retention`` (default 7 days in the org)."""
        cutoff = datetime.now(UTC) - retention
        with self.engine.begin() as conn:
            res = conn.execute(delete(idempotency).where(idempotency.c.created_at < cutoff))
        return int(res.rowcount or 0)

    def close(self) -> None:
        if self._listener is not None:
            self._listener.close()
        self.notifier.close()
