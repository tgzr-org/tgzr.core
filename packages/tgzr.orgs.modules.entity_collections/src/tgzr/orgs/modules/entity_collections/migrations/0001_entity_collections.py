"""entity_collections tables (V3-D66): collections, their levels, the member index, views
(tgzr 0.400: one fresh history, V3-D85)

Revision ID: entity_collections_0400
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision = "entity_collections_0400"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "entity_collections_collections",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("type", sa.String(100), nullable=False),
        sa.Column("root_id", sa.String(36), nullable=False, index=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.String(2000), nullable=False),
        sa.Column("attributes", sa.JSON, nullable=False),
        sa.Column("members", sa.JSON, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
    )
    op.create_table(
        "entity_collections_levels",
        sa.Column("collection_id", sa.String(36), primary_key=True),
        sa.Column("entity_id", sa.String(36), primary_key=True),
        sa.Column("operations", sa.JSON, nullable=False),
        sa.Column("attributes", sa.JSON, nullable=False),
        sa.Column("member_attributes", sa.JSON, nullable=False),
        sa.Column("changed_by", sa.String, nullable=True),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer, nullable=False),
    )
    op.create_table(
        "entity_collections_member_index",
        sa.Column("collection_id", sa.String(36), primary_key=True),
        sa.Column("level_id", sa.String(36), primary_key=True),
        sa.Column("member_id", sa.String(36), primary_key=True, index=True),
    )
    op.create_table(
        "entity_collections_views",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("root_id", sa.String(36), nullable=False, index=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.String(2000), nullable=False),
        sa.Column("criteria", sa.JSON, nullable=False),
        sa.Column("columns", sa.JSON, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("group_by", sa.JSON, nullable=False, server_default=sa.text("'[]'")),
    )


def downgrade() -> None:
    for table in (
        "entity_collections_views",
        "entity_collections_member_index",
        "entity_collections_levels",
        "entity_collections_collections",
    ):
        op.drop_table(table)
