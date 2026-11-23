"""Database selection and engines for the org (D5, D7).

The event log, projection tables and keys share one database and one write
engine, so a projection update and its checkpoint commit together. The engine
setup itself (SQLite pragmas, ``BEGIN IMMEDIATE``) lives in
:func:`tgzr.orgs.eventstore.make_engine`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sqlalchemy import Engine
from sqlalchemy.engine import URL
from tgzr.orgs.eventstore import make_engine as _make_engine
from tgzr.orgs.eventstore import sqlite_url

__all__ = ["StoreConfig", "make_engine"]


@dataclass(frozen=True)
class StoreConfig:
    """Database selection. Same code for both backends (D5)."""

    backend: Literal["sqlite", "postgres"]
    sqlite_path: str = "org.sqlite"
    pg_host: str = "127.0.0.1"
    pg_port: int = 5432
    pg_user: str = "tgzr"
    pg_password: str = ""
    pg_dbname: str = "tgzr"
    pg_schema: str = "public"
    pg_pool_size: int = 10

    def url(self) -> URL | str:
        if self.backend == "sqlite":
            return sqlite_url(self.sqlite_path)
        return URL.create(
            "postgresql+psycopg",
            username=self.pg_user,
            password=self.pg_password,
            host=self.pg_host,
            port=self.pg_port,
            database=self.pg_dbname,
        )


def make_engine(config: StoreConfig, *, read_only: bool = False) -> Engine:
    """Write engine (log, projections, keys, migrations) or read-only engine (queries)."""
    return _make_engine(
        config.url(),
        read_only=read_only,
        pool_size=config.pg_pool_size,
        pg_schema=config.pg_schema if config.backend == "postgres" else None,
    )
