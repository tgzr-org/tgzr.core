"""jobs table (headless-and-farm.md, V3-D27)

Revision ID: jobs_0001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision = "jobs_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "jobs_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("entity_id", sa.String(36), nullable=False, index=True),
        sa.Column("title", sa.String, nullable=False),
        sa.Column("farm", sa.String(64), nullable=False, index=True),
        sa.Column("job_type", sa.String(128), nullable=False),
        sa.Column("profile", sa.String(128), nullable=False),
        sa.Column("lock_hash", sa.String(128), nullable=False),
        sa.Column("entry", sa.String, nullable=True),
        sa.Column("inputs_hash", sa.String(128), nullable=False),
        sa.Column("submitted_by", sa.String, nullable=False),
        sa.Column("external_id", sa.String, nullable=True),
        sa.Column("state", sa.String(16), nullable=False, index=True),
        sa.Column("attempt", sa.Integer, nullable=False),
        sa.Column("node", sa.String, nullable=True),
        sa.Column("percent", sa.Float, nullable=True),
        sa.Column("message", sa.Text, nullable=True),
        sa.Column("exit_code", sa.Integer, nullable=True),
        sa.Column("reason", sa.Text, nullable=True),
        sa.Column("outputs_ref", sa.String, nullable=True),
        sa.Column("logs_ref", sa.String, nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True, index=True),
        sa.Column("version", sa.Integer, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("jobs_jobs")
