"""tasks board tables (V3: tasks are entities; this module keeps their assignments)

Revision ID: tasks_0001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision = "tasks_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tasks_assignments",
        sa.Column("task_id", sa.String(36), primary_key=True),
        sa.Column("done", sa.Boolean, nullable=False),
        sa.Column("assignee_id", sa.String(36), nullable=True, index=True),
        sa.Column("version", sa.Integer, nullable=False),
    )
    op.create_table(
        "tasks_people",
        sa.Column("person_id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String, nullable=True),
        sa.Column("archived", sa.Boolean, nullable=False),
        sa.Column("member_id", sa.String(64), nullable=True, index=True),
    )


def downgrade() -> None:
    op.drop_table("tasks_people")
    op.drop_table("tasks_assignments")
