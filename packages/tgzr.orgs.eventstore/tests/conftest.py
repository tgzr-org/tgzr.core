"""Fixtures of the event store tests: one database per test, on SQLite and PostgreSQL.

PostgreSQL: ``TGZR_TEST_PG_URL`` when set (CI), otherwise one local ``pgserver``
instance per session. Each test gets a fresh schema. Without a server the
``postgres`` tests are skipped, unless ``TGZR_REQUIRE_PG=1`` (then they fail).
"""

from __future__ import annotations

import os
import tempfile
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from es_db import Db
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy.engine import make_url
from tgzr.orgs.eventstore import (
    EventStore,
    sqlite_url,
)

BACKENDS = ["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)]


def _no_pg(reason: str) -> None:
    if os.environ.get("TGZR_REQUIRE_PG") == "1":
        pytest.fail(f"PostgreSQL is required (TGZR_REQUIRE_PG=1) but {reason}")
    pytest.skip(f"no PostgreSQL: {reason}")


def _libpq(url: str) -> str:
    """A psycopg conninfo URL from a SQLAlchemy or libpq URL."""
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def pg_admin_url() -> Iterator[str]:
    """A libpq URL of a PostgreSQL database the tests may create schemas in."""
    env = os.environ.get("TGZR_TEST_PG_URL")
    if env:
        yield _libpq(env)
        return
    try:
        import pgserver  # pyright: ignore[reportMissingTypeStubs]
    except ImportError:
        _no_pg("TGZR_TEST_PG_URL is not set and pgserver is not installed")
        return
    # A stable data directory: initdb runs once per machine, later sessions start fast.
    pgdata = Path(tempfile.gettempdir()) / "tgzr-core-pgserver"
    try:
        server: Any = pgserver.get_server(pgdata, cleanup_mode="stop")  # pyright: ignore[reportUnknownMemberType]
    except Exception as exc:  # noqa: BLE001
        _no_pg(f"pgserver failed to start ({exc})")
        return
    try:
        yield str(server.get_uri())
    finally:
        server.cleanup()


@pytest.fixture
def pg_schema(pg_admin_url: str) -> Iterator[Callable[[], str]]:
    """Creates fresh schemas on demand; drops them after the test."""
    import psycopg

    made: list[str] = []

    def new_schema() -> str:
        name = "t_" + uuid.uuid4().hex[:12]
        with psycopg.connect(pg_admin_url, autocommit=True) as conn:
            conn.execute(f'CREATE SCHEMA "{name}"'.encode())
        made.append(name)
        return name

    yield new_schema
    with psycopg.connect(pg_admin_url, autocommit=True) as conn:
        for name in made:
            conn.execute(f'DROP SCHEMA IF EXISTS "{name}" CASCADE'.encode())


def _make_db(backend: str, request: pytest.FixtureRequest, tmp_path: Path) -> Db:
    if backend == "sqlite":
        return Db("sqlite", sqlite_url(str(tmp_path / "org.sqlite")))
    admin: str = request.getfixturevalue("pg_admin_url")
    new_schema: Callable[[], str] = request.getfixturevalue("pg_schema")
    url = make_url(admin).set(drivername="postgresql+psycopg").render_as_string(hide_password=False)
    return Db("postgres", url, pg_schema=new_schema())


@pytest.fixture(params=BACKENDS)
def db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Db]:
    d = _make_db(str(request.param), request, tmp_path)
    yield d
    d.close()


@pytest.fixture
def sqlite_db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Db]:
    d = _make_db("sqlite", request, tmp_path)
    yield d
    d.close()


@pytest.fixture
def pg_db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Db]:
    d = _make_db("postgres", request, tmp_path)
    yield d
    d.close()


@pytest.fixture
def store(db: Db) -> EventStore:
    return db.store()


# ---------------------------------------------------------------------------
# OpenTelemetry: the global tracer provider can be set once per process, and in
# a full run another package's tests may set it first. tgzr.libs.telemetry
# installs a switching provider; its testing.capture() points it at an
# in-memory exporter for one test.
# ---------------------------------------------------------------------------


@pytest.fixture
def spans() -> Iterator[InMemorySpanExporter]:
    from tgzr.libs.telemetry.testing import capture

    with capture("tgzr.eventstore.test") as captured:
        yield captured.span_exporter
