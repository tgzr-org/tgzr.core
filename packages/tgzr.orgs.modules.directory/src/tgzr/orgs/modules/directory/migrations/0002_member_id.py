"""directory_people.member_id (D52)

Revision ID: directory_0002
Revises: directory_0001
"""

import sqlalchemy as sa
from alembic import op

revision = "directory_0002"
down_revision = "directory_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # No rebuild needed: no event linked a person to a member before this.
    op.add_column("directory_people", sa.Column("member_id", sa.String(64), nullable=True))
    op.create_index("ix_directory_people_member_id", "directory_people", ["member_id"])


def downgrade() -> None:
    op.drop_index("ix_directory_people_member_id", table_name="directory_people")
    op.drop_column("directory_people", "member_id")
