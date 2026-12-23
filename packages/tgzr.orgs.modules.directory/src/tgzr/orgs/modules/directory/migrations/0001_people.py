"""directory_people table (tgzr 0.400: one fresh history, V3-D85)

Revision ID: directory_0400
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision = "directory_0400"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "directory_people",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String, nullable=True),
        sa.Column("email", sa.String, nullable=True),
        sa.Column("archived", sa.Boolean, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("member_id", sa.String(64), nullable=True),  # the org member this person is (D52)
    )
    op.create_index("ix_directory_people_member_id", "directory_people", ["member_id"])


def downgrade() -> None:
    op.drop_index("ix_directory_people_member_id", table_name="directory_people")
    op.drop_table("directory_people")
