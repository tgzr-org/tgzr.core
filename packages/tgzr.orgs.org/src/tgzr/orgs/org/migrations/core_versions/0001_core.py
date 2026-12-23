"""org core tables (tgzr 0.400: one fresh history, V3-D85)

The event store's tables (event-store.md, "Tables"), the org's own
``installed_modules`` and the blob links (V3-D79). Written out explicitly rather
than taken from ``tgzr.orgs.eventstore.schema`` so this revision never changes
meaning. A database of an org from before 0.400 has another revision: it is
refused (``Org.check_log_format``), never upgraded.

Revision ID: core_0400
Revises:
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "core_0400"
down_revision = None
branch_labels = None
depends_on = None

_Json = sa.JSON().with_variant(JSONB(), "postgresql")
_Position = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "events",
        sa.Column("position", _Position, sa.Identity(always=True), primary_key=True),
        sa.Column("event_id", sa.String(36), nullable=False, unique=True),
        sa.Column("stream_type", sa.String(200), nullable=False),
        sa.Column("stream_id", sa.String(200), nullable=False),
        sa.Column("stream_version", sa.Integer, nullable=False),
        sa.Column("event_type", sa.String(200), nullable=False),
        sa.Column("schema_version", sa.Integer, nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor", sa.String(400), nullable=False),
        sa.Column("app", sa.String(200), nullable=False),
        sa.Column("module", sa.String(100), nullable=False),
        sa.Column("command_id", sa.String(36), nullable=True),
        sa.Column("correlation_id", sa.String(36), nullable=True),
        sa.Column("causation_id", sa.String(36), nullable=True),
        sa.Column("access_object", sa.String(200), nullable=False),
        sa.Column("traceparent", sa.String(64), nullable=True),
        sa.Column("data", _Json, nullable=False),
        sa.Column("metadata", _Json, nullable=False),
        sa.UniqueConstraint("stream_type", "stream_id", "stream_version", name="uq_events_stream_version"),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_events_event_type_position", "events", ["event_type", "position"])
    op.create_index("ix_events_stream_type_position", "events", ["stream_type", "position"])
    op.create_index("ix_events_access_object_position", "events", ["access_object", "position"])
    op.create_index("ix_events_correlation_id", "events", ["correlation_id"])
    op.create_table(
        "followers",
        sa.Column("name", sa.String(200), primary_key=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("position", sa.BigInteger, nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("last_error", sa.Text, nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "dead_letters",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("follower", sa.String(200), nullable=False),
        sa.Column("position", sa.BigInteger, nullable=False),
        sa.Column("event_id", sa.String(36), nullable=False),
        sa.Column("error", sa.Text, nullable=False),
        sa.Column("traceback", sa.Text, nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("first_failed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_failed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("resolved_by", sa.String(400), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_dead_letters_follower", "dead_letters", ["follower"])
    op.create_index("ix_dead_letters_state", "dead_letters", ["state"])
    op.create_table(
        "idempotency",
        sa.Column("principal", sa.String(400), primary_key=True),
        sa.Column("key", sa.String(200), primary_key=True),
        sa.Column("request_hash", sa.String(128), nullable=False),
        sa.Column("command_id", sa.String(36), nullable=False),
        sa.Column("response", _Json, nullable=False),
        sa.Column("position", sa.BigInteger, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_idempotency_created_at", "idempotency", ["created_at"])
    op.create_table(
        "subject_keys",
        sa.Column("subject_id", sa.String(200), primary_key=True),
        sa.Column("wrapped_key", sa.LargeBinary, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "erased_subjects",
        sa.Column("subject_id", sa.String(200), primary_key=True),
        sa.Column("erased_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "installed_modules",
        sa.Column("namespace", sa.String(64), primary_key=True),
        sa.Column("version", sa.String(64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    # Blob links (V3-D79): which purpose and object each blob is used for. Size and content
    # type are filled from the store when a link is first shown, if not known at upload.
    op.create_table(
        "org_blob_links",
        sa.Column("sha256", sa.String(64), primary_key=True),
        sa.Column("purpose", sa.String(200), primary_key=True),
        sa.Column("object", sa.String(400), primary_key=True),
        sa.Column("uploader", sa.String(400), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=True),
        sa.Column("content_type", sa.String(200), nullable=True),
    )
    op.create_index("ix_org_blob_links_object", "org_blob_links", ["purpose", "object"])


def downgrade() -> None:
    op.drop_index("ix_org_blob_links_object", "org_blob_links")
    for t in (
        "org_blob_links",
        "installed_modules",
        "erased_subjects",
        "subject_keys",
        "idempotency",
        "dead_letters",
        "followers",
        "events",
    ):
        op.drop_table(t)
