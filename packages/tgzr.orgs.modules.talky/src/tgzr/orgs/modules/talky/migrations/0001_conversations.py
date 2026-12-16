"""talky conversations: messages, followers, reactions, mentions and read markers (V3-D76)

Revision ID: talky_0001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision = "talky_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "talky_conversations",
        sa.Column("entity_id", sa.String(36), primary_key=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("prune_before", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "talky_messages",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("entity_id", sa.String(36), nullable=False),
        sa.Column("author", sa.String(64), nullable=False),
        sa.Column("body", sa.Text, nullable=True),
        sa.Column("mentions", sa.JSON, nullable=False),
        sa.Column("attachments", sa.JSON, nullable=False),
        sa.Column("reply_to", sa.String(36), nullable=True),
        sa.Column("thread_root", sa.String(36), nullable=True),
        sa.Column("asked_entity_id", sa.String(36), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted", sa.Boolean, nullable=False),
    )
    op.create_index("ix_talky_messages_timeline", "talky_messages", ["entity_id", "posted_at"])
    op.create_index("ix_talky_messages_thread", "talky_messages", ["thread_root", "posted_at"])
    op.create_index("ix_talky_messages_posted_at", "talky_messages", ["posted_at"])
    op.create_table(
        "talky_followers",
        sa.Column("entity_id", sa.String(36), primary_key=True),
        sa.Column("member", sa.String(64), primary_key=True),
        sa.Column("level", sa.String(16), nullable=False),
    )
    op.create_index("ix_talky_followers_member", "talky_followers", ["member"])
    op.create_table(
        "talky_reactions",
        sa.Column("message_id", sa.String(36), primary_key=True),
        sa.Column("member", sa.String(64), primary_key=True),
        sa.Column("emoji", sa.String(32), primary_key=True),
    )
    op.create_table(
        "talky_mentions",
        sa.Column("message_id", sa.String(36), primary_key=True),
        sa.Column("member", sa.String(64), primary_key=True),
        sa.Column("entity_id", sa.String(36), nullable=False),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_talky_mentions_member", "talky_mentions", ["member", "posted_at"])
    op.create_table(
        "talky_read_markers",
        sa.Column("member", sa.String(64), primary_key=True),
        sa.Column("entity_id", sa.String(36), primary_key=True),
        sa.Column("read_until", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    for t in (
        "talky_read_markers",
        "talky_mentions",
        "talky_reactions",
        "talky_followers",
        "talky_messages",
        "talky_conversations",
    ):
        op.drop_table(t)
