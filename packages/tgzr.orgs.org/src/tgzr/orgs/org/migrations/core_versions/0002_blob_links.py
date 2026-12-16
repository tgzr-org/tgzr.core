"""blob links (V3-D79): which purpose and object each blob is used for

Revision ID: core_0002
Revises: core_0001
"""

import sqlalchemy as sa
from alembic import op

revision = "core_0002"
down_revision = "core_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "org_blob_links",
        sa.Column("sha256", sa.String(64), primary_key=True),
        sa.Column("purpose", sa.String(200), primary_key=True),
        sa.Column("object", sa.String(400), primary_key=True),
        sa.Column("uploader", sa.String(400), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_org_blob_links_object", "org_blob_links", ["purpose", "object"])


def downgrade() -> None:
    op.drop_index("ix_org_blob_links_object", "org_blob_links")
    op.drop_table("org_blob_links")
