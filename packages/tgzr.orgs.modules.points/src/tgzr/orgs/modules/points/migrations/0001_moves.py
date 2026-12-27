"""points: the wallets' history (V3-D89)

Revision ID: points_0001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision = "points_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "points_moves",
        sa.Column("position", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("wallet", sa.String(36), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("amount", sa.Integer, nullable=False),
        sa.Column("what", sa.String(16), nullable=False),
        sa.Column("other", sa.String(500), nullable=False),
        sa.Column("org", sa.String(500), nullable=False),
        sa.Column("given", sa.Integer, nullable=False),
        sa.Column("app", sa.String(100), nullable=False),
        sa.Column("reference", sa.String(200), nullable=False),
        sa.Column("rule", sa.String(100), nullable=False),
        sa.Column("reason", sa.String(200), nullable=False),
    )
    op.create_index("ix_points_moves_wallet", "points_moves", ["wallet"])


def downgrade() -> None:
    op.drop_table("points_moves")
