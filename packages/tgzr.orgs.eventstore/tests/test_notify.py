"""Wake-ups (event-store.md "Reading", "Wake-up")."""

from __future__ import annotations

import threading
import time

import pytest
from es_db import Db
from es_domain import append_tasks
from tgzr.orgs.eventstore import EventStore
from tgzr.orgs.eventstore.notify import Notifier


def _later(delay: float, fn: object) -> threading.Thread:
    def run() -> None:
        time.sleep(delay)
        fn()  # type: ignore[operator]

    t = threading.Thread(target=run)
    t.start()
    return t


def test_wait_for_new_returns_at_once_when_behind(store: EventStore) -> None:
    append_tasks(store, "a")
    t0 = time.monotonic()
    assert store.wait_for_new(0, timeout=5)
    assert time.monotonic() - t0 < 0.5
    assert not store.wait_for_new(1, timeout=0.2)


def test_wait_for_new_wakes_on_a_local_append(db: Db) -> None:
    store = db.store(poll_interval=30)  # only the local signal can wake it in time
    t = _later(0.2, lambda: append_tasks(store, "a"))
    t0 = time.monotonic()
    assert store.wait_for_new(0, timeout=5)
    assert time.monotonic() - t0 < 1.5
    t.join()


def test_sqlite_wait_for_new_sees_a_write_from_another_engine(sqlite_db: Db) -> None:
    """Another process (the CLI) writes: the 1 s poll of MAX(position) wakes the reader."""
    reader = sqlite_db.store()
    writer = sqlite_db.store(sqlite_db.engine())
    t = _later(0.1, lambda: append_tasks(writer, "from the CLI"))
    t0 = time.monotonic()
    assert reader.wait_for_new(0, timeout=5)
    assert time.monotonic() - t0 < 1.5
    t.join()


@pytest.mark.postgres
def test_pg_listen_wakes_a_reader_in_another_process(pg_db: Db) -> None:
    reader = pg_db.store(poll_interval=30)  # LISTEN, not the poll, must wake it
    writer = pg_db.store(pg_db.engine(), listen=False)
    time.sleep(0.2)  # the LISTEN connection is up
    t = _later(0.2, lambda: append_tasks(writer, "elsewhere"))
    t0 = time.monotonic()
    assert reader.wait_for_new(0, timeout=5)
    assert time.monotonic() - t0 < 1.5
    t.join()
    assert reader.notifier.known == 1


@pytest.mark.postgres
def test_pg_notify_from_another_schema_does_not_advance_known(pg_db: Db) -> None:
    """Orgs in two schemas of one database share the NOTIFY channel: a payload
    from schema A must not make schema B believe it holds that position."""
    import es_db

    assert pg_db.pg_schema is not None
    store_a = pg_db.store(poll_interval=30)
    # Org B: another schema of the same database, with its own tables.
    other_schema = pg_db.pg_schema + "_b"
    with store_a.engine.begin() as conn:
        conn.exec_driver_sql(f'CREATE SCHEMA "{other_schema}"')
    db_b = es_db.Db("postgres", pg_db.url, pg_schema=other_schema)
    try:
        store_b = db_b.store(poll_interval=30)
        time.sleep(0.2)
        gen_b = store_b.notifier.generation
        append_tasks(store_a, *[f"t{i}" for i in range(5)])
        deadline = time.monotonic() + 5
        while store_b.notifier.generation == gen_b and time.monotonic() < deadline:
            time.sleep(0.02)
        assert store_b.notifier.generation > gen_b, "B's listener received the NOTIFY"
        assert store_b.notifier.known == 0
        assert not store_b.wait_for_new(0, timeout=0.2)
        assert store_a.notifier.known == 5
    finally:
        db_b.close()
        with store_a.engine.begin() as conn:
            conn.exec_driver_sql(f'DROP SCHEMA "{other_schema}" CASCADE')


def test_notifier_signals() -> None:
    reads = {"max": 0}
    n = Notifier(lambda: reads["max"], poll_interval=0.05)
    gen = n.generation
    n.poke()
    assert n.wait_signal(gen, 1) == gen + 1
    n.published(3)
    assert n.known == 3
    n.published(2)  # never goes back
    assert n.known == 3
    reads["max"] = 7
    assert n.wait(5, timeout=2)  # the poll finds 7
    assert n.known == 7
    n.close()
    assert not n.wait(100, timeout=1)


def test_notifier_survives_a_failing_poll() -> None:
    def broken() -> int:
        raise RuntimeError("database down")

    n = Notifier(broken, poll_interval=0.02)
    assert not n.wait(0, timeout=0.1)
