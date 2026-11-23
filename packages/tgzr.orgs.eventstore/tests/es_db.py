"""The test database helper of the event store tests (used by conftest.py)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from es_domain import es_metadata
from sqlalchemy import Engine
from tgzr.orgs.eventstore import (
    EventStore,
    FollowerScheduler,
    LogFollower,
    SqlKeyStore,
    create_tables,
    generate_master_key,
    make_engine,
)


@dataclass
class Db:
    """One test database: makes engines, stores and schedulers, and closes them."""

    backend: str
    url: str
    pg_schema: str | None = None
    master_key: str = field(default_factory=generate_master_key)
    _engines: list[Engine] = field(default_factory=list[Engine])
    _stores: list[EventStore] = field(default_factory=list[EventStore])
    _schedulers: list[FollowerScheduler] = field(default_factory=list[FollowerScheduler])
    _created: bool = False

    @property
    def is_postgres(self) -> bool:
        return self.backend == "postgres"

    def engine(self, **kwargs: Any) -> Engine:
        if self.pg_schema is not None:
            kwargs.setdefault("pg_schema", self.pg_schema)
        engine = make_engine(self.url, **kwargs)
        self._engines.append(engine)
        if not self._created:
            create_tables(engine)
            es_metadata.create_all(engine)
            self._created = True
        return engine

    def store(self, engine: Engine | None = None, *, keystore: bool = True, **kwargs: Any) -> EventStore:
        engine = engine or self.engine()
        ks = SqlKeyStore(engine, self.master_key) if keystore else None
        store = EventStore(engine, keystore=ks, **kwargs)
        self._stores.append(store)
        return store

    def scheduler(self, store: EventStore, followers: Iterable[LogFollower[Any]], **kwargs: Any) -> FollowerScheduler:
        kwargs.setdefault("backoff_base", 0.001)
        sched = FollowerScheduler(store, followers, **kwargs)
        self._schedulers.append(sched)
        return sched

    def close(self) -> None:
        for sched in self._schedulers:
            sched.stop()
        for store in self._stores:
            store.close()
        for engine in self._engines:
            engine.dispose()
