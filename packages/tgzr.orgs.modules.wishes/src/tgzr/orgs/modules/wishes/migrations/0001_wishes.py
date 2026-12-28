"""wishes: the wishes and their votes (V3-D89)

Revision ID: wishes_0001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision = "wishes_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "wishes_wishes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("search", sa.Text, nullable=False),
        sa.Column("author", sa.String(64), nullable=False),
        sa.Column("wishlist", sa.String(36), nullable=False),
        sa.Column("status", sa.String(50), nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("merged_into", sa.String(36), nullable=True),
        sa.Column("entity_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_wishes_wishes_status", "wishes_wishes", ["status"])
    op.create_index("ix_wishes_wishes_entity_id", "wishes_wishes", ["entity_id"])
    op.create_table(
        "wishes_votes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("wish_id", sa.String(36), nullable=False),
        sa.Column("member", sa.String(64), nullable=False),
        sa.Column("amount", sa.Integer, nullable=False),
        sa.Column("confirmed", sa.Boolean, nullable=False),
        sa.Column("prepared_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_wishes_votes_wish_id", "wishes_votes", ["wish_id"])
    op.create_index("ix_wishes_votes_member", "wishes_votes", ["member"])


def downgrade() -> None:
    op.drop_table("wishes_votes")
    op.drop_table("wishes_wishes")
