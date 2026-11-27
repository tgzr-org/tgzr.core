"""messages mailboxes: the recipients' deliveries and the senders' messages (V3-D45)

Revision ID: messages_0001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision = "messages_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "messages_deliveries",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("message_id", sa.String(36), nullable=False, index=True),
        sa.Column("recipient", sa.String(64), nullable=False, index=True),
        sa.Column("sender", sa.String(300), nullable=False),
        sa.Column("sender_label", sa.String(100), nullable=False),
        sa.Column("subject", sa.String, nullable=True),
        sa.Column("body", sa.String, nullable=True),
        sa.Column("body_format", sa.String(16), nullable=False),
        sa.Column("tags", sa.JSON, nullable=False),
        sa.Column("entity_id", sa.String(36), nullable=True),
        sa.Column("in_reply_to", sa.String(36), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("read", sa.Boolean, nullable=False),
        sa.Column("first_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("category", sa.String(60), nullable=False),
        sa.Column("archived", sa.Boolean, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
    )
    op.create_table(
        "messages_sent",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("sender", sa.String(300), nullable=False, index=True),
        sa.Column("to", sa.JSON, nullable=False),
        sa.Column("recipients", sa.JSON, nullable=False),
        sa.Column("subject", sa.String, nullable=True),
        sa.Column("body", sa.String, nullable=True),
        sa.Column("body_format", sa.String(16), nullable=False),
        sa.Column("tags", sa.JSON, nullable=False),
        sa.Column("entity_id", sa.String(36), nullable=True),
        sa.Column("in_reply_to", sa.String(36), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("messages_sent")
    op.drop_table("messages_deliveries")
