"""Value types of the event store API (event-store.md, "Appending", "Reading")."""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from tgzr.orgs.contract import DomainEvent, StoredEvent

__all__ = [
    "ORG_SELF",
    "AppendBatch",
    "AppendContext",
    "AppendResult",
    "EventFilter",
    "Idempotency",
    "NewEvent",
    "StreamAppend",
    "Tracking",
    "new_id",
    "uuid7",
]

ORG_SELF = "org:self"


def uuid7() -> uuid.UUID:
    """A time-ordered UUID (RFC 9562 version 7): 48 bits of milliseconds, then random."""
    ms = time.time_ns() // 1_000_000
    rand = int.from_bytes(os.urandom(10), "big")
    value = (ms & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76  # version
    value |= ((rand >> 62) & 0xFFF) << 64  # rand_a, 12 bits
    value |= 0b10 << 62  # variant
    value |= rand & ((1 << 62) - 1)  # rand_b
    return uuid.UUID(int=value)


def new_id() -> str:
    return str(uuid7())


@dataclass(frozen=True)
class NewEvent:
    """One event to append: its class (for topic, version and personal fields)
    and its JSON payload."""

    event_cls: type[DomainEvent]
    data: Mapping[str, Any]
    occurred_at: datetime | None = None
    event_id: str | None = None

    @classmethod
    def of(cls, event: DomainEvent, occurred_at: datetime | None = None) -> NewEvent:
        return cls(type(event), event.model_dump(mode="json"), occurred_at)


@dataclass(frozen=True)
class StreamAppend:
    """Events appended to one stream at ``expected_version`` (the stream's
    current version; 0 for a new stream)."""

    stream_type: str
    stream_id: str
    expected_version: int
    events: tuple[NewEvent, ...]
    access_object: str = ORG_SELF

    def __post_init__(self) -> None:
        if self.expected_version < 0:
            raise ValueError("expected_version must be >= 0")


@dataclass(frozen=True)
class AppendContext:
    """Who acts, through which app, for which module; and the causal chain.

    The command bus fills it (it replaces V2's contextvar stamping in domain.py).
    Ids are generated when left out. ``traceparent`` is taken from the current
    OpenTelemetry span when left out.
    """

    actor: str
    module: str
    app: str = ""
    command_id: str = field(default_factory=new_id)
    correlation_id: str | None = None
    causation_id: str | None = None
    traceparent: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict[str, Any])

    @property
    def effective_correlation_id(self) -> str:
        return self.correlation_id or self.command_id


@dataclass(frozen=True)
class Idempotency:
    """``(principal, key)`` identifies a request; ``request_hash`` its content
    (V3-D7). ``response`` is stored and returned on replay (the API's answer)."""

    principal: str
    key: str
    request_hash: str
    response: Mapping[str, Any] = field(default_factory=dict[str, Any])


@dataclass(frozen=True)
class Tracking:
    """Move ``follower``'s checkpoint from ``from_position`` to ``to_position`` in
    the append's transaction (exactly-once reactions, D24)."""

    follower: str
    from_position: int
    to_position: int


@dataclass(frozen=True)
class Unchanged:
    """Append only if the log holds no event of ``filter`` after ``position``: what was decided from
    those events (a name is free) is still true. Checked with the appends serialized."""

    filter: EventFilter
    position: int


@dataclass(frozen=True)
class AppendBatch:
    streams: tuple[StreamAppend, ...]
    context: AppendContext
    idempotency: Idempotency | None = None
    tracking: Tracking | None = None
    unchanged: tuple[Unchanged, ...] = ()


@dataclass(frozen=True)
class AppendResult:
    command_id: str
    first_position: int | None
    last_position: int | None
    event_ids: tuple[str, ...]
    replayed: bool = False
    response: Mapping[str, Any] = field(default_factory=dict[str, Any])

    @property
    def position(self) -> int:
        """The position of the last appended event, 0 if none (V2's ``save`` result)."""
        return self.last_position or 0


def _frozen(values: Iterable[str] | None) -> frozenset[str]:
    return frozenset(values or ())


@dataclass(frozen=True)
class EventFilter:
    """Filters for reading the log, always applied in SQL before ``LIMIT``.

    An empty field means "no filter on this column"; fields combine with AND.
    """

    event_types: frozenset[str] = frozenset()
    stream_types: frozenset[str] = frozenset()
    stream_ids: frozenset[str] = frozenset()
    access_objects: frozenset[str] = frozenset()
    correlation_id: str | None = None

    @classmethod
    def of(
        cls,
        *,
        event_types: Iterable[str] | None = None,
        stream_types: Iterable[str] | None = None,
        stream_ids: Iterable[str] | None = None,
        access_objects: Iterable[str] | None = None,
        correlation_id: str | None = None,
    ) -> EventFilter:
        return cls(
            _frozen(event_types), _frozen(stream_types), _frozen(stream_ids), _frozen(access_objects), correlation_id
        )

    @property
    def is_empty(self) -> bool:
        return not (
            self.event_types or self.stream_types or self.stream_ids or self.access_objects or self.correlation_id
        )

    def matches(self, event: StoredEvent) -> bool:
        """The same filter in Python, for events already in memory (the store
        always filters in SQL)."""
        return (
            (not self.event_types or event.event_type in self.event_types)
            and (not self.stream_types or event.stream_type in self.stream_types)
            and (not self.stream_ids or event.stream_id in self.stream_ids)
            and (not self.access_objects or event.access_object in self.access_objects)
            and (not self.correlation_id or event.correlation_id == self.correlation_id)
        )
