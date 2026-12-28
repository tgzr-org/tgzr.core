"""tgzr.orgs.eventstore: the org's event log (V3-D4 to V3-D8).

A thin event store of our own over SQLAlchemy Core, on SQLite and PostgreSQL:

- :class:`EventStore`: append (one transaction: idempotency, tracking,
  encryption, optimistic concurrency), filtered reads in SQL, wake-ups;
- :class:`OrgAggregate` and :func:`event`: aggregates without a library;
- :class:`FollowerScheduler` with :class:`Projection`, :class:`Reaction` and
  :class:`InternalFollower`: one log follower with checkpoints, backoff, dead
  letters and admin actions;
- :mod:`~tgzr.orgs.eventstore.crypto`: crypto-shredding of personal data;
- :mod:`~tgzr.orgs.eventstore.schemas`: event JSON Schemas (export, check).
"""

from tgzr.orgs.contract import DomainEvent, StoredEvent

from ._version import __version__ as __version__
from .aggregate import OrgAggregate, aggregate_class, aggregate_type_of_event, event, event_class, event_types
from .crypto import SqlKeyStore, generate_master_key
from .engine import make_engine, sqlite_url
from .errors import (
    AggregateNotFound,
    ConcurrencyError,
    EventStoreError,
    IdempotencyKeyReused,
    LogChanged,
    SubjectErased,
    UnknownFollower,
)
from .follower import (
    DeadLetter,
    FollowerScheduler,
    InternalFollower,
    LogFollower,
    Projection,
    Reaction,
    ReactionTx,
)
from .schema import core_metadata, create_tables
from .store import EventStore
from .types import (
    ORG_SELF,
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

__all__ = [
    "ORG_SELF",
    "AggregateNotFound",
    "AppendBatch",
    "AppendContext",
    "AppendResult",
    "ConcurrencyError",
    "DeadLetter",
    "DomainEvent",
    "EventFilter",
    "EventStore",
    "EventStoreError",
    "FollowerScheduler",
    "Idempotency",
    "IdempotencyKeyReused",
    "InternalFollower",
    "LogChanged",
    "LogFollower",
    "NewEvent",
    "OrgAggregate",
    "Projection",
    "Reaction",
    "ReactionTx",
    "SqlKeyStore",
    "StoredEvent",
    "StreamAppend",
    "SubjectErased",
    "Tracking",
    "Unchanged",
    "UnknownFollower",
    "__version__",
    "aggregate_class",
    "aggregate_type_of_event",
    "core_metadata",
    "create_tables",
    "event",
    "event_class",
    "event_types",
    "generate_master_key",
    "make_engine",
    "new_id",
    "sqlite_url",
]
