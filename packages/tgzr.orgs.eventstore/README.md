# tgzr.orgs.eventstore

The event log of a tgzr org (V3-D4 to V3-D8): a thin event store of our own over
SQLAlchemy Core, on SQLite (default) and PostgreSQL, with the same code. It
replaces the `eventsourcing` library.

- **`EventStore`**: `append(AppendBatch)` in one transaction (serialized appends,
  idempotency keys, follower tracking, encryption of personal fields, optimistic
  concurrency per stream), `read(after, limit, filter)` with every filter in SQL
  before `LIMIT`, `load(aggregate_cls, id)`, `wait_for_new`.
- **`OrgAggregate`, `event`**: aggregates without a library. Events are frozen
  pydantic models (`tgzr.orgs.contract.DomainEvent`) declared inside the aggregate.
- **`FollowerScheduler`** with **`Projection`**, **`Reaction`** and
  **`InternalFollower`**: one log follower for every reader, with checkpoints,
  retries with backoff, dead letters (`park`) or `halt`, and the admin actions
  `retry`, `skip`, `resume`, `rebuild`, `resolve`.
- **`crypto`**: crypto-shredding (per-subject AES-256-GCM keys wrapped by the
  org's master key; erasure deletes the key).
- **`schemas`**: event JSON Schemas, `export_schemas` and `check_schemas`.

Tables (`events`, `followers`, `dead_letters`, `idempotency`, `subject_keys`,
`erased_subjects`) are defined in `schema.py`. The org creates them through its
Alembic history; tests call `create_tables(engine)`.

```python
from tgzr.orgs.eventstore import AppendContext, EventStore, create_tables, make_engine, sqlite_url

engine = make_engine(sqlite_url("org.sqlite"))
create_tables(engine)
store = EventStore(engine)
task = Task(title="draft")  # an OrgAggregate subclass
store.append_aggregates(task, context=AppendContext(actor="https://idp|alice", module="tasks"))
```

PostgreSQL needs the `postgres` extra (`psycopg`).

## Tests

From the repository root: `uv run pytest packages/tgzr.orgs.eventstore`. The
PostgreSQL tests (marker `postgres`) use `TGZR_TEST_PG_URL` when set, otherwise a
local `pgserver` instance when installed, and are skipped otherwise;
`TGZR_REQUIRE_PG=1` turns a missing server into an error (`tgzr.tools.devops ci test` sets it).
