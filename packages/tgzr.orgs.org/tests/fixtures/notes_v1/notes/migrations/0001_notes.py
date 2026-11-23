"""notes table

Revision ID: notes_0001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision = "notes_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("notes_notes", sa.Column("id", sa.String(36), primary_key=True), sa.Column("text", sa.String))


def downgrade() -> None:
    op.drop_table("notes_notes")
