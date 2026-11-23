"""SQLAlchemy engines for the org database (ported from tgzr.orgs.org/db.py).

One write engine per org process, shared by the event store, projections and
the key store, so a projection update and its checkpoint commit together (D7).
Queries use a read-only engine.

SQLite: WAL, foreign keys, ``secure_delete`` (erased data does not linger in
free pages), and ``BEGIN IMMEDIATE`` for writers, which also serializes
appends (event-store.md, "Appending").
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import URL, make_url

__all__ = ["make_engine", "sqlite_url"]


def sqlite_url(path: str) -> str:
    return f"sqlite+pysqlite:///{path}"


def make_engine(
    url: str | URL,
    *,
    read_only: bool = False,
    pool_size: int = 10,
    pg_schema: str | None = None,
    echo: bool = False,
) -> Engine:
    """A write engine (``read_only=False``) or a read-only engine for ``url``.

    ``url`` is a SQLAlchemy URL: ``sqlite+pysqlite:///path/org.sqlite`` or
    ``postgresql+psycopg://user:pw@host:5432/db``.
    """
    url = make_url(url)
    if url.get_backend_name() == "sqlite":
        engine = create_engine(
            url,
            connect_args={"timeout": 10, "check_same_thread": False},
            echo=echo,
        )

        @event.listens_for(engine, "connect")
        def _on_connect(dbapi_conn: Any, _record: Any) -> None:  # pyright: ignore[reportUnusedFunction]
            dbapi_conn.isolation_level = None  # we issue BEGIN ourselves
            dbapi_conn.execute("PRAGMA journal_mode=WAL")
            dbapi_conn.execute("PRAGMA foreign_keys=ON")
            dbapi_conn.execute("PRAGMA secure_delete=ON")
            if read_only:
                dbapi_conn.execute("PRAGMA query_only=ON")

        @event.listens_for(engine, "begin")
        def _on_begin(conn: Any) -> None:  # pyright: ignore[reportUnusedFunction]
            # Writers take the write lock up front so read-then-write
            # transactions cannot deadlock on lock upgrade; readers use a
            # deferred BEGIN (never blocked under WAL).
            conn.exec_driver_sql("BEGIN" if read_only else "BEGIN IMMEDIATE")

        return engine

    if url.get_backend_name() != "postgresql":
        raise ValueError(f"unsupported database {url.get_backend_name()!r}: use SQLite or PostgreSQL (D5)")
    options: list[str] = []
    if pg_schema:
        options.append(f"-csearch_path={pg_schema}")
    if read_only:
        options.append("-cdefault_transaction_read_only=on")
    connect_args = {"options": " ".join(options)} if options else {}
    return create_engine(url, connect_args=connect_args, pool_size=pool_size, echo=echo, pool_pre_ping=True)
