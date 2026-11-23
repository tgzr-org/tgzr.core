"""The event store's tables (event-store.md, "Tables").

The org creates them through its core Alembic history (D15); tests and tools
can call :func:`create_tables`. SQLAlchemy Core only, same code on SQLite and
PostgreSQL (D5).
"""

from __future__ import annotations

from sqlalchemy import (
    JSON,
    BigInteger,
    Column,
    DateTime,
    Engine,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB

__all__ = [
    "core_metadata",
    "create_tables",
    "dead_letters",
    "erased_subjects",
    "events",
    "followers",
    "idempotency",
    "subject_keys",
]

core_metadata = MetaData()

_Json = JSON().with_variant(JSONB(), "postgresql")
_Position = BigInteger().with_variant(Integer(), "sqlite")  # SQLite: INTEGER PRIMARY KEY is the rowid

events = Table(
    "events",
    core_metadata,
    Column("position", _Position, Identity(always=True), primary_key=True),
    Column("event_id", String(36), nullable=False, unique=True),
    Column("stream_type", String(200), nullable=False),
    Column("stream_id", String(200), nullable=False),
    Column("stream_version", Integer, nullable=False),
    Column("event_type", String(200), nullable=False),
    Column("schema_version", Integer, nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("actor", String(400), nullable=False),
    Column("app", String(200), nullable=False, default=""),
    Column("module", String(100), nullable=False),
    Column("command_id", String(36), nullable=True),
    Column("correlation_id", String(36), nullable=True),
    Column("causation_id", String(36), nullable=True),
    Column("access_object", String(200), nullable=False),
    Column("traceparent", String(64), nullable=True),
    Column("data", _Json, nullable=False),
    Column("metadata", _Json, nullable=False),
    UniqueConstraint("stream_type", "stream_id", "stream_version", name="uq_events_stream_version"),
    Index("ix_events_event_type_position", "event_type", "position"),
    Index("ix_events_stream_type_position", "stream_type", "position"),
    Index("ix_events_access_object_position", "access_object", "position"),
    Index("ix_events_correlation_id", "correlation_id"),
    sqlite_autoincrement=True,  # positions are never reused
)

followers = Table(
    "followers",
    core_metadata,
    Column("name", String(200), primary_key=True),
    Column("kind", String(20), nullable=False),
    Column("position", BigInteger, nullable=False, default=0),
    Column("status", String(20), nullable=False, default="running"),
    Column("attempts", Integer, nullable=False, default=0),
    Column("last_error", Text, nullable=True),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

dead_letters = Table(
    "dead_letters",
    core_metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("follower", String(200), nullable=False, index=True),
    Column("position", BigInteger, nullable=False),
    Column("event_id", String(36), nullable=False),
    Column("error", Text, nullable=False),
    Column("traceback", Text, nullable=False),
    Column("attempts", Integer, nullable=False),
    Column("first_failed_at", DateTime(timezone=True), nullable=False),
    Column("last_failed_at", DateTime(timezone=True), nullable=False),
    Column("state", String(20), nullable=False, default="parked", index=True),
    Column("resolved_by", String(400), nullable=True),
    Column("resolved_at", DateTime(timezone=True), nullable=True),
)

idempotency = Table(
    "idempotency",
    core_metadata,
    Column("principal", String(400), primary_key=True),
    Column("key", String(200), primary_key=True),
    Column("request_hash", String(128), nullable=False),
    Column("command_id", String(36), nullable=False),
    Column("response", _Json, nullable=False),
    Column("position", BigInteger, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, index=True),
)

# Ported unchanged from tgzr.orgs.org/crypto.py (D28).
subject_keys = Table(
    "subject_keys",
    core_metadata,
    Column("subject_id", String(200), primary_key=True),
    Column("wrapped_key", LargeBinary, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)
erased_subjects = Table(
    "erased_subjects",
    core_metadata,
    Column("subject_id", String(200), primary_key=True),
    Column("erased_at", DateTime(timezone=True), nullable=False),
)


def create_tables(engine: Engine) -> None:
    """Create the store's tables if missing (tests, tools; the org uses Alembic)."""
    with engine.begin() as conn:
        core_metadata.create_all(conn)
