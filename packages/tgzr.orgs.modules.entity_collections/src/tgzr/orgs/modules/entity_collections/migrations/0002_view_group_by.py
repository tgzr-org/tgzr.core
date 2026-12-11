"""entity_collections: a view's default grouping (group_by)

Revision ID: entity_collections_0002
Revises: entity_collections_0001
"""

import sqlalchemy as sa
from alembic import op

revision = "entity_collections_0002"
down_revision = "entity_collections_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("entity_collections_views") as batch:
        batch.add_column(sa.Column("group_by", sa.JSON, nullable=False, server_default=sa.text("'[]'")))


def downgrade() -> None:
    with op.batch_alter_table("entity_collections_views") as batch:
        batch.drop_column("group_by")
