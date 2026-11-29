"""jobs: outputs on completion and caused_by (V3-D56)

Revision ID: jobs_0002
Revises: jobs_0001
"""

import sqlalchemy as sa
from alembic import op

revision = "jobs_0002"
down_revision = "jobs_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("jobs_jobs") as batch:
        batch.add_column(sa.Column("outputs", sa.JSON, nullable=True))
        batch.add_column(sa.Column("caused_by", sa.String, nullable=True))
        batch.create_index("ix_jobs_jobs_caused_by", ["caused_by"])


def downgrade() -> None:
    with op.batch_alter_table("jobs_jobs") as batch:
        batch.drop_index("ix_jobs_jobs_caused_by")
        batch.drop_column("caused_by")
        batch.drop_column("outputs")
