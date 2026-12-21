"""blob links keep the blob's size and content type, for the Blobs admin pages

Revision ID: core_0003
Revises: core_0002
"""

import sqlalchemy as sa
from alembic import op

revision = "core_0003"
down_revision = "core_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Nullable: links made before this revision get them from the store when first shown.
    with op.batch_alter_table("org_blob_links") as batch:
        batch.add_column(sa.Column("size", sa.BigInteger(), nullable=True))
        batch.add_column(sa.Column("content_type", sa.String(200), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("org_blob_links") as batch:
        batch.drop_column("content_type")
        batch.drop_column("size")
