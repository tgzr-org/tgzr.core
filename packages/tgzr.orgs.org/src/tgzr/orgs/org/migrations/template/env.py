"""Shared Alembic environment for the org core and every module.

The org runs Alembic programmatically and passes the connection and the
version table (one per module: ``alembic_version_<namespace>``) through
``config.attributes``; module packages ship only revision files.
"""

from alembic import context

config = context.config
connection = config.attributes["connection"]
version_table = config.attributes["version_table"]

context.configure(
    connection=connection,
    target_metadata=None,
    version_table=version_table,
    transaction_per_migration=False,
)

with context.begin_transaction():
    context.run_migrations()
