"""links tables, with how each link was made (V3-D90)

Until 1.1.0 the tables had no migrations. They are projections: they are dropped, made again and
filled from the log (``rebuild_on_upgrade``).

Revision ID: links_0001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision = "links_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("links_links", if_exists=True)
    op.drop_table("links_policy", if_exists=True)
    op.create_table(
        "links_links",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("direction", sa.String(16), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("peer_url", sa.String(500), nullable=False),
        sa.Column("peer_name", sa.String(200), nullable=False),
        sa.Column("peer_issuer", sa.String(500), nullable=False),
        sa.Column("by_code", sa.Boolean, nullable=False),
        sa.Column("peer_key", sa.String(100), nullable=False),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("message", sa.String(2000), nullable=False),
        sa.Column("connections", sa.JSON, nullable=False),
        sa.Column("grants", sa.JSON, nullable=False),
        sa.Column("reason", sa.String(2000), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
    )
    op.create_table(
        "links_policy",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("auto_accept", sa.JSON, nullable=False),
        sa.Column("default_grants", sa.JSON, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("links_policy")
    op.drop_table("links_links")
