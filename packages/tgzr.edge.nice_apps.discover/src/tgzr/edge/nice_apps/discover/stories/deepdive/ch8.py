"""Chapter 8 of the Tech Deep Dive: under the hood.

The event store, its followers (projections, reactions, subscriptions), the HTTP API,
authentication on the org side, telemetry, and how the platform is built, checked and shipped.
"""

from __future__ import annotations

from ...deck import Slide, SlideContext
from .dkit import Edge, Node, chapter, concept, diagram, split


def divider(s: SlideContext) -> None:
    chapter(
        s,
        8,
        "Under the hood",
        "The event store, the followers that read it, the API around it, and how the platform ships.",
        [
            "event store",
            "followers",
            "projections",
            "reactions",
            "idempotency",
            "schemas",
            "API",
            "auth",
            "telemetry",
            "releases",
        ],
    )


NOTES_DIVIDER = """
This chapter is the lowest level of the platform: what happens inside an org when a command
arrives, and how the code that does it is built and released.

- The **event store** (`tgzr.orgs.eventstore`) is our own thin store over SQLAlchemy Core
  (V3-D4). It holds the log, the followers' checkpoints, the dead letters, the idempotency
  records and the per-person encryption keys.
- One generic **log follower** (V3-D6) runs every reader of the log: module projections,
  module reactions and internal readers.
- The **HTTP API** of `tgzr.orgs.org` wraps it: command and query envelopes, problem
  documents, and a Server-Sent Events stream.
- **Authentication** turns a token into a principal; **telemetry** follows a command from the
  desktop to the reactors.
- The **monorepo** `tgzr.core` builds and releases every platform package in lockstep.

Nobody needs this chapter to write a module or an app: the module API hides the store. It
explains why the guarantees hold (exactly once, read your writes, rebuilds), and where to look
when something goes wrong.
"""


# -- the map -------------------------------------------------------------------------------


def command_path(s: SlideContext) -> None:
    s.title("One command through the org")
    nodes = [
        Node(
            "client",
            "Client",
            160,
            250,
            260,
            110,
            icon="laptop",
            sub="OrgSession",
            info="A NiceApp, a reactor, a DCC plugin or a script. It sends a command envelope with its "
            "token, and optionally an Idempotency-Key header.",
        ),
        Node(
            "api",
            "HTTP API",
            600,
            250,
            280,
            110,
            icon="globe",
            sub="POST /commands",
            info="FastAPI routes of tgzr.orgs.org. The token is verified and becomes a Principal; "
            "errors are application/problem+json.",
        ),
        Node(
            "bus",
            "Command bus",
            1060,
            250,
            280,
            110,
            icon="key",
            sub="permission, handler",
            info="The single place where the permission check runs. It loads the aggregate, runs the "
            "module's handler and appends the pending events.",
        ),
        Node(
            "store",
            "Event store",
            1060,
            500,
            280,
            110,
            icon="history",
            sub="events table",
            step=2,
            accent=True,
            info="One transaction: idempotency, optimistic concurrency per stream, encryption of personal "
            "fields, insert. Each event gets the next global position.",
        ),
        Node(
            "sched",
            "Follower scheduler",
            600,
            500,
            280,
            110,
            icon="tree",
            sub="checkpoints",
            step=3,
            info="One FollowerScheduler per org process runs every follower on a small thread pool, woken "
            "after each append. Each follower keeps its position in the followers table.",
        ),
        Node(
            "proj",
            "Projections",
            160,
            750,
            260,
            110,
            icon="chart",
            sub="<ns>_* tables",
            step=3,
            info="Read models. A batch of events is applied to the tables and the checkpoint moved in one "
            "transaction. Queries read them.",
        ),
        Node(
            "react",
            "Reactions",
            600,
            750,
            280,
            110,
            icon="spark",
            sub="exactly once",
            step=3,
            info="Module code run once per matching event. The commands it produces are appended together "
            "with the move of its checkpoint.",
        ),
        Node(
            "sse",
            "SSE stream",
            1060,
            750,
            280,
            110,
            icon="cloud",
            sub="/events/stream",
            step=4,
            info="Server-Sent Events: each event the caller may read, with its position as the SSE id, "
            "and checkpoint comments while idle.",
        ),
        Node(
            "reactor",
            "Reactors, apps",
            1480,
            750,
            280,
            110,
            icon="server",
            sub="Last-Event-ID",
            step=4,
            info="External followers. They resume after a dropped connection with Last-Event-ID, so "
            "nothing is missed or repeated.",
        ),
    ]
    edges = [
        Edge("client", "api", "envelope"),
        Edge("api", "bus", "principal"),
        Edge("bus", "store", "append", step=2),
        Edge("store", "sched", "wake up", step=3),
        Edge("sched", "proj", "events", step=3),
        Edge("sched", "react", "", step=3),
        Edge("react", "store", "commands", step=3, dashed=True),
        Edge("store", "sse", "notify", step=4),
        Edge("sse", "reactor", "events", step=4),
        Edge("api", "proj", "queries", step=5, dashed=True),
    ]
    diagram(s, nodes, edges)


NOTES_MAP = """
The path of one command, which the rest of the chapter takes apart. Hover a box for its role.

1. A **client** (`OrgSession` from `tgzr.orgs.connect`) posts a command envelope to
   `POST /commands`, with its bearer token.
2. The **API** verifies the token and builds a `Principal`. The **command bus** checks the
   command's permission on its object, loads the aggregate from its stream, runs the module's
   handler and collects the aggregate's pending events.
3. The **event store** appends them in one transaction and gives each event the next global
   position. The command's answer carries that position.
4. The store wakes the **follower scheduler**. Projections apply the new events to their tables;
   reactions run module code and append the commands it produced (dashed arrow).
5. The store's notifier also wakes every open **SSE stream**, which sends the events each caller
   may read to reactors and apps.
6. A **query** (dashed, step 5) reads the projections. With `min_position` set to the command's
   position, it waits until they have caught up: read your writes.

Projections are not updated in the command's transaction: they follow the log, a few
milliseconds behind. That is what makes them rebuildable, and `min_position` closes the gap
when a client needs it.
"""


# -- the event store -----------------------------------------------------------------------


def store_concept(s: SlideContext) -> None:
    concept(
        s,
        "The event store",
        subtitle="One append-only log per org database (V3-D4, V3-D5)",
        used=[
            "Every change in an org is an **event** in one log",
            "Modules never write the log: the bus appends for them",
            "**SQLite** by default, **PostgreSQL** for larger teams",
            "Positions order everything: queries, streams, checkpoints",
        ],
        built=[
            "Our own thin store over SQLAlchemy Core",
            "One `events` table, a global `position` per event",
            "Streams: `stream_type`, `stream_id`, `stream_version`",
            "Metadata in columns: filters run in SQL",
            "Appends serialized, one transaction each",
            "Unique (stream, version): optimistic concurrency",
        ],
        dev=[
            "`OrgAggregate` and `@event`: state from its own events",
            "`store.append_aggregates(...)`",
            "`ConcurrencyError`: reload the aggregate and retry",
            "`store.read(after=N, filter=EventFilter.of(...))`",
            "`store.load(Ticket, ticket_id)` replays a stream",
        ],
    )


NOTES_STORE = """
**Why our own store (V3-D4).** V2 used the `eventsourcing` library, but only for the append table
and the aggregate base class, at a high cost: private API use, two connection stacks on one
SQLite file, metadata as opaque JSON filtered in Python after the SQL `LIMIT`. External stores
did not fit "one Python service, SQLite by default". `tgzr.orgs.eventstore` is a few hundred lines
of SQLAlchemy Core, the same code on SQLite and PostgreSQL.

**The `events` table.** Each row has a global `position` (never reused), an `event_id` (a time
ordered UUID), its stream (`stream_type`, `stream_id`, `stream_version`), `event_type` and
`schema_version`, then who and why in columns (V3-D5): `actor`, `app`, `module`, `command_id`,
`correlation_id`, `causation_id`, `access_object`, `traceparent`. Only the payload (`data`) is
JSON. Every filter (event types, streams, access objects) runs in SQL before `LIMIT`.

**Ordering and concurrency.** Appends are serialized (a PostgreSQL advisory lock, SQLite
`BEGIN IMMEDIATE`), so positions become visible in order and a reader of `after=N` never skips a
later commit. Each stream is appended at an `expected_version`; a unique constraint on (stream,
version) turns a concurrent write into a `ConcurrencyError`.

**Other tables.** `followers` (checkpoints), `dead_letters`, `idempotency`, `subject_keys` and
`erased_subjects` (crypto-shredding). They are created by the org's core Alembic history.
"""


def append_code(s: SlideContext) -> None:
    split(
        s,
        "Appending events",
        [
            "A handler changes an aggregate: its events are **pending**",
            "The bus appends them with an `AppendContext`: who, which module",
            "The expected version is the one loaded: a concurrent write fails",
            "Personal fields are encrypted before the insert",
            "The answer: positions and event ids, or a replay",
        ],
        """
from tgzr.orgs.eventstore import (
    AppendContext, EventStore, Idempotency, make_engine, sqlite_url,
)

store = EventStore(make_engine(sqlite_url("org.db")))

ticket = store.load(Ticket, ticket_id)  # replays its stream
ticket._close()                         # one pending event
result = store.append_aggregates(
    ticket,
    context=AppendContext(actor=actor, module="tickets"),
    idempotency=Idempotency(actor, key, request_hash),
)
print(result.last_position, result.replayed)
""",
        caption="What the command bus does, simplified",
        size=26,
        left_w=600,
    )


NOTES_APPEND = """
Module code never calls the store: it returns or changes an aggregate, and the command bus does
what this slide shows. It is still useful to know what one append does, in **one transaction**:

1. **Serialize** the append (PostgreSQL `pg_advisory_xact_lock`, SQLite `BEGIN IMMEDIATE`).
2. **Idempotency**: when the request carries a key already recorded for this principal, return
   the stored result (`replayed=True`); the same key with another request raises
   `IdempotencyKeyReused`.
3. **Tracking**: for a reaction, move its checkpoint with a compare-and-set (next slides).
4. **Encrypt** the fields an event declares in `PERSONAL_FIELDS`, with a key per person.
5. **Insert** the events after checking each stream's `expected_version`.
6. **Record** the idempotency row, then `NOTIFY tgzr_events` on PostgreSQL.

`AppendContext` carries the actor (`<issuer>|<subject>`), the app, the module, and the causal
chain: a `command_id`, a `correlation_id` (the first command of a chain) and a `causation_id`
(the event that caused this command). The current OpenTelemetry `traceparent` is stored too.

`AppendResult` gives `first_position`, `last_position`, the `event_ids` and `replayed`. The API
returns the last position to the client, which can pass it as `min_position` to a query.
`Ticket` is the example aggregate of the `tgzr-org-module` skill.
"""


# -- followers and projections ---------------------------------------------------------------


def followers_concept(s: SlideContext) -> None:
    concept(
        s,
        "Followers and projections",
        subtitle="One generic log follower for every reader (V3-D6)",
        used=[
            "**Projections** keep the query tables up to date",
            "**Reactions** run module code once per event",
            "The entity tree and the access index are projections too",
            "Admins: `tgzr.orgs.org followers list`",
            "`/health` and metrics show lag and halted followers",
        ],
        built=[
            "One `LogFollower` class, one `FollowerScheduler`",
            "A checkpoint row per follower in `followers`",
            "Woken after each append: an idle follower costs nothing",
            "Projection: table writes and checkpoint, one transaction",
            "Retries with backoff (1 s to 60 s), then **halt** or **park**",
        ],
        dev=[
            "Subclass `Projection`: `name`, `metadata`, `handle`",
            "`event_types`: read only these (filtered in SQL)",
            "`handle` must depend only on the events",
            "Rebuild: empty the tables, position 0, replay",
            "`followers resume | skip | rebuild <name>`",
            "Queries with `min_position`: read your writes",
        ],
    )


NOTES_FOLLOWERS = """
**One follower for everything (V3-D6).** V2 had three near-identical runner loops, and one poison
event blocked a follower forever. V3 has one `LogFollower` with three kinds: `projection` (the
handler's table writes and the checkpoint in one transaction), `reaction` (one event at a time,
its commands appended with its checkpoint) and `internal` (a checkpoint only).

**Scheduling.** One `FollowerScheduler` per org process runs every follower on a thread pool of
at most 8 workers. The store's notifier wakes it: in process after each commit, through
`LISTEN tgzr_events` on PostgreSQL, and by a 1 s check of the head position for writes from other
processes on SQLite. A caught-up follower costs nothing.

**Failures.** A failing batch is retried event by event; a failing event is retried with backoff
(1 s, 2 s, 4 s... at most 60 s) up to `max_attempts` (5). Then the policy applies: projections
**halt** by default (a skipped event would make the read model silently wrong), reactions **park**
the event in `dead_letters` and continue. A module may declare a projection `on_failure = "park"`.

**Rebuilds.** `rebuild` calls the projection's `reset` (which deletes the rows of its tables; the
schema belongs to the module's migrations), sets its position to 0 and replays the log. Queries
answer `503 projection_rebuilding` meanwhile. Erasing a person rebuilds the projections that
declare `holds_personal_data`.
"""


def projection_code(s: SlideContext) -> None:
    split(
        s,
        "A projection",
        [
            "Tables prefixed with the namespace: `tasks_*`",
            "Another module's events are the way to use its data",
            "Tables come from the module's Alembic migrations",
            "A rebuild deletes the rows, never the tables",
            "A query names the projections it waits for",
        ],
        """
class BoardProjection(Projection):
    name = "tasks.board"
    metadata = metadata                # tasks_assignments, ...
    holds_personal_data = True         # copies people's names
    event_types = frozenset({
        "tasks.Assignment.Assigned",
        "directory.Person.Renamed",
    })

    def handle(self, conn, ev: StoredEvent) -> None:  # no commit
        match ev.event_type:
            case "tasks.Assignment.Assigned":
                conn.execute(update(assignments)
                    .where(assignments.c.task_id == ev.aggregate_id)
                    .values(assignee_id=ev.data["person_id"]))

module.projection(BoardProjection())
""",
        caption="tgzr.orgs.modules.tasks, server.py (shortened)",
        size=26,
        code_size=19,
        left_w=560,
    )


NOTES_PROJECTION = """
This is the projection of the first-party `tasks` module, shortened: the real one handles four
`tasks.Assignment` events and four `directory.Person` events, and keeps two tables
(`tasks_assignments`, `tasks_people`).

- `name` is `<namespace>.<name>`; every table in `metadata` must start with `<namespace>_`. The
  org refuses to load a module that breaks these rules.
- `event_types` is turned into an `EventFilter`, so the follower reads only those rows of the
  log, in SQL. Without it a projection reads the whole log.
- `handle(conn, ev)` gets one `StoredEvent` and the connection of the follower's transaction.
  It must not commit: the scheduler commits the batch with the new checkpoint, so a restart
  resumes exactly where it stopped.
- `holds_personal_data = True` because it copies people's names: erasing a person rebuilds it.

**Reading other modules.** The `tasks` module builds its own view of people from the `directory`
module's public events. A module never reads another module's tables, and can only command and
load its own aggregates.

**Reading it.** A query handler (`@module.query(contract.board, ...)`) reads these tables through
a read-only connection. `projections=("tasks.board",)` on a query names what `min_position`
waits for (default: all of the module's projections); after 2 s the org answers
`503 projection_lagging`.
"""


# -- reactions, idempotency, dead letters ----------------------------------------------------


def reactions_concept(s: SlideContext) -> None:
    concept(
        s,
        "Reactions, retries and dead letters",
        subtitle="Exactly once inside the org, applied once from outside (V3-D7)",
        used=[
            "A module reacts to events: `@module.reaction(...)`",
            "Clients retry safely with an `Idempotency-Key` header",
            "A retry answers the original result: `replayed`",
            "Failed events wait in **dead letters** for an admin",
            "`followers dead-letters`, `retry <id>`, `resolve <id>`",
        ],
        built=[
            "A reaction's commands are appended with a `Tracking`",
            "Tracking: compare-and-set of its checkpoint, same transaction",
            "A crash never applies a reaction twice",
            "`idempotency` table: (principal, key) to hash and result",
            "Same key, other request: `idempotency_key_reused`",
            "Keys are kept 7 days",
        ],
        dev=[
            "`ctx.dispatch(...)`: your own module's commands",
            "`wait_for_projection(name, ev.position)`",
            "Reactors: `tgzr.orgs.reactors.sdk` sends the keys",
            "Reactors: delivered at least once, applied once",
            "No personal values in exception messages",
        ],
    )


NOTES_REACTIONS = """
**Module reactions are exactly once.** A reaction's `handle` records its effects on a
`ReactionTx` (aggregates to save, streams to append). The scheduler appends them with a
`Tracking(follower, from_position, to_position)`: in the same transaction, the follower's
checkpoint moves from its last position to the event's, with a compare-and-set. If another
runner already moved it, or the process crashed after the commit, the second attempt fails the
compare-and-set and nothing is appended twice. A new reaction processes the whole log once.

**Idempotency keys (V3-D7).** Commands from outside cannot share the org's transaction. A client
sends an `Idempotency-Key` header; the store records `(principal, key)` with a hash of the whole
request (canonical JSON) and the result, in the append's transaction. A retry returns the stored
result with `"replayed": true` and the header `Idempotent-Replayed: true`, even if the aggregate
changed since. The reactor SDK generates keys from the reactor's name, the rule and the event
id, so its at-least-once delivery becomes effectively once. Rows are pruned after 7 days.

**Dead letters.** A reaction that fails on an event (after 5 attempts with backoff) parks it in
`dead_letters` with the error and the traceback, and continues with the next event. An admin
fixes the cause, then `tgzr.orgs.org followers retry <id>` (or `resolve <id>` to drop it). Error
texts are shown to admins, so they must name ids and event types only, never personal values.
"""


# -- events are public API -------------------------------------------------------------------


def public_api_concept(s: SlideContext) -> None:
    concept(
        s,
        "Events are public API",
        subtitle="Schemas, upcasters, personal data and migrations (V3-D8)",
        used=[
            "Modules, reactors and apps read each other's events",
            "The org serves `GET /schemas/<type>/v<N>`",
            "Erase a person: `tgzr.orgs.org subjects erase <id>`",
            "Installs and upgrades run each module's migrations",
        ],
        built=[
            "One JSON Schema per event type and version",
            "`class_version` and `upcast_vN_vN+1`, applied on read",
            "Personal fields encrypted with a key per person",
            "Erasure deletes the key: the values read as `None`",
            "One Alembic version table per module",
            "`alembic_version_<namespace>`, its own history",
        ],
        dev=[
            "Change events additively, or bump `class_version`",
            "`tgzr.orgs.org schemas export <package>`, commit",
            "`tgzr.orgs.org schemas check` before a release",
            "`PERSONAL_FIELDS`, `DATA_SUBJECT` on events",
            "`tgzr.orgs.org new-migration <dir> <namespace>`",
        ],
    )


NOTES_PUBLIC_API = """
**Events never change in the log**, but the code that reads them does. So events are treated as
public API.

- **JSON Schemas (V3-D8).** Events are pydantic models (`DomainEvent`). `schemas export` writes
  one schema per event type and version into the module package
  (`schemas/events/<event_type>/v<N>.json`); `schemas check` fails on a missing or stale file and
  on an incompatible change without a new `class_version`. The org serves them at
  `GET /schemas/<event_type>/v<N>`. Personal fields carry `x-tgzr-personal: true`.
- **Upcasters.** A breaking change sets `class_version = N+1` and adds a static
  `upcast_vN_vN+1(data) -> dict`. The store applies the chain when it reads an older row, so
  handlers only see the current shape. Upcasters see personal fields still encrypted.
- **Crypto-shredding.** Fields in `PERSONAL_FIELDS` are encrypted with a key per person (the
  `DATA_SUBJECT` field, by default the aggregate id), wrapped by the org's master key in
  `subject_keys`. `subjects erase` deletes the key and records the subject in `erased_subjects`:
  the values read as `None` everywhere, and the projections holding personal data are rebuilt.
- **Migrations.** Each migration set, the core and each module namespace, has its own Alembic
  history and version table (`alembic_version_tasks`), so modules version their tables
  independently. Uninstalling a module downgrades it to base: its tables go, its events stay.
"""


# -- the HTTP API ----------------------------------------------------------------------------


def http_api(s: SlideContext) -> None:
    split(
        s,
        "The HTTP API",
        [
            "`POST /commands`, `POST /queries`: typed envelopes (V3-D9)",
            "Errors: `application/problem+json`, stable codes",
            "`GET /events/stream`: Server-Sent Events (V3-D11)",
            "Resume with `Last-Event-ID`, a log position",
            "Only the events the caller may read are sent",
        ],
        """
from tgzr.orgs.connect import ClientCredentials, OrgSession

tokens = ClientCredentials.for_org(org_url, client_id, secret)
with OrgSession(org_url, tokens) as session:
    stream = session.stream(
        last_event_id=saved,           # resume after this position
        event_types=["tasks.Assignment.Assigned"],
        on_checkpoint=save,            # moved past hidden events
    )
    with stream:
        for ev in stream:
            print(ev.position, ev.event_type, ev.data)
            save(stream.position)
""",
        caption="Following the log from a script or a reactor",
        size=26,
        left_w=600,
    )


NOTES_HTTP_API = """
The org's API is small and generic (V3-D9): it does not have one route per command.

- **Commands.** `POST /commands` takes `{"command": "tasks.Assignment.assign", "aggregate_id",
  "expected_version", "payload"}` and answers `{"command_id", "aggregate_id", "position",
  "events", "replayed"}`. **Queries.** `POST /queries` takes `{"query", "params",
  "min_position"}` and answers `{"position", "result"}`; `GET /queries/<ns>/<name>` is the same
  with flat parameters. Typed calls come from each module's contract (`CommandRef`, `QueryRef`,
  V3-D10), so there is no generated SDK to keep up to date.
- **Problems.** Every error is RFC 9457 `application/problem+json` with a stable `type` code:
  `validation`, `permission_denied` (naming the permission and the object), `rejected`,
  `conflict`, `idempotency_key_reused`, `projection_lagging`... Clients get a `ProblemError`.
- **Server-Sent Events (V3-D11).** `GET /events/stream` sends `id: <position>`, `event: <type>`
  and the event as JSON. A client resumes with the standard `Last-Event-ID` header; with neither
  it nor `after` it gets live events only. `: checkpoint N` comments let it move past events it
  may not read, and keep the connection alive while idle. The stream ends when the token expires
  and the principal is re-checked every 30 s.

`EventStream` (from `session.stream`) reconnects on its own with `Last-Event-ID` and backoff,
refreshes an expired token, and raises `AccessRevoked` when the service is removed.
"""


# -- authentication --------------------------------------------------------------------------


def auth_concept(s: SlideContext) -> None:
    concept(
        s,
        "Authentication on the org side",
        subtitle="People through OIDC, machines through credentials the org issues",
        used=[
            "People sign in with their TGZR id (OIDC with PKCE)",
            "The desktop shares one token with every app",
            "Services: `tgzr.orgs.org services create <name>`",
            "Farm nodes act for the submitter with a **job token**",
        ],
        built=[
            "The org is an OAuth 2 resource server: one issuer",
            "PyJWT: signature from the JWKS, `iss`, `aud`, `exp`",
            "A user is (issuer, subject), never an email",
            "Service tokens: short JWTs signed by the org (V3-D55)",
            "Job tokens: one job, its commands only (V3-D33)",
            "Deny by default: one policy check, `Principal.allows`",
        ],
        dev=[
            "`ClientCredentials.for_org(url, client_id, secret)`",
            "`POST /services/token`: a 15 minute token",
            "`services rotate <id>`: the old secret stops at once",
            "`GET /.well-known/jwks.json`: the job tokens' key",
            "`GET /me`: who the org says you are",
        ],
    )


NOTES_AUTH = """
**People.** The org trusts one configured OIDC issuer and validates access tokens with PyJWT:
the signature against the issuer's JWKS (refetched when an unknown `kid` appears, rate-limited),
then `iss`, `aud`, `exp` and `nbf`, asymmetric algorithms only. A user is the pair (issuer,
subject). What a member may do comes from relations, never from the token; the first sign-in
claims an invitation by verified email and joins the invitation's groups. The desktop signs in
once and shares the token with every app.

**Services (V3-D55).** Reactors and integrations get no identity provider client. `services create`
issues a client id (`tgzr-svc-...`) and a secret shown once; the org keeps only its hash. The
service exchanges it at `POST /services/token` for a short JWT signed with the org's own key
(15 minutes by default). Removing the service refuses its tokens at once.

**Farm jobs (V3-D33).** A farm node must not hold a member's refresh token. The org signs a job
token with its own Ed25519 key: the submitter as subject, the job id, the allowed commands and the
lock hash. It is accepted only on `POST /commands` and `GET /locks/...`, for that job, and refused
once the job is finished.

Every route, the command bus, the query bus, the log and subscriptions go through the same
`Principal`: deny by default, one policy check.
"""


# -- telemetry -------------------------------------------------------------------------------


def telemetry_concept(s: SlideContext) -> None:
    concept(
        s,
        "Telemetry",
        subtitle="OpenTelemetry traces and metrics, end to end (V3-D28)",
        used=[
            "Off by default: nothing leaves the process",
            "Set `OTEL_EXPORTER_OTLP_ENDPOINT` to export",
            "Any OpenTelemetry backend, OTLP over HTTP",
            "Prometheus `/metrics` when enabled",
            "JSON logs carry the trace ids",
        ],
        built=[
            "`tgzr.libs.telemetry`: one setup for every process",
            "Each event row stores its `traceparent`",
            "Followers link their spans to the command's trace",
            "`tgzr.orgs.connect` sends `traceparent` on requests",
            "`tgzr.append.duration`, `tgzr.follower.lag`",
        ],
        dev=[
            '`setup_telemetry("acme.reactor")`',
            "`get_tracer(__name__)`, `get_meter(__name__)`",
            "`inject_env` and `extract_env` for child processes",
            "`testing.capture()` in tests",
            "Never put emails or names in attributes",
        ],
    )


NOTES_TELEMETRY = """
**One trace from the desktop to the reactor (V3-D28).** A request from `tgzr.orgs.connect` carries
the W3C `traceparent` of the current span (when OpenTelemetry is installed in that process). The
org's command span wraps the `tgzr.append` span, and the append stores the trace context on every
event row. Followers start their own spans with a **link** to that context, so a projection or a
reaction that runs later still points to the command that caused it. The SSE stream sends the
`traceparent` with each event, and the reactor SDK continues the trace. `inject_env` and `extract_env`
pass the trace context to a child process (`TRACEPARENT`).

**`tgzr.libs.telemetry`** is the single setup: `setup_telemetry(service_name)` configures traces,
metrics and logs. Export is OTLP over HTTP and only when `OTEL_EXPORTER_OTLP_ENDPOINT` is set;
the standard `OTEL_SDK_DISABLED` and `OTEL_*_EXPORTER` variables apply. A Prometheus `/metrics`
endpoint is served by the org when `TGZR_TELEMETRY_METRICS_ENABLED=true`.

**Metrics** include `tgzr.append.duration`, `tgzr.append.events`, `tgzr.idempotency.replays`,
`tgzr.command.duration`, `tgzr.follower.lag`, `tgzr.follower.halted`,
`tgzr.follower.dead_letters` and `tgzr.sse.connections`.

Resources and attributes never hold user emails or names: ids only.
"""


# -- the monorepo and releases ---------------------------------------------------------------


def releases(s: SlideContext) -> None:
    split(
        s,
        "The monorepo and its releases",
        [
            "One uv workspace: every platform package in `packages/`",
            "One tag `vX.Y.Z` releases all of them (V3-D3)",
            "Versions from the tag (hatch-vcs); V3 is `0.3xx`",
            "Siblings pinned `==X.Y.Z` at build time",
            "Checks run on your own machine (V3-D46)",
            "GitHub Actions only build the executables and the image",
        ],
        """
uv sync --all-packages                  # every package, editable
uv run tgzr.tools.devops ci all         # workspace, lint, types,
                                        # skills, schemas, contracts,
                                        # docs, test
uv run python tools/release.py check    # the workspace is consistent
git tag v0.330                          # one tag for every package
uv run python tools/release.py build --version 0.330
# upload the wheels to the TGZR index, then push the tag
uv run tgzr.tools.devops image build --version 0.330 --latest
""",
        lang="bash",
        caption="A release of tgzr.core",
        size=26,
        left_w=600,
    )


NOTES_RELEASES = """
**One repository, one version (V3-D1, V3-D3).** `tgzr.core` is a uv workspace with every platform
package under `packages/`. In the repository, packages name their `tgzr.*` siblings without a
version. Each takes its version from the repository's git tag with hatch-vcs. V3 releases are
numbered `0.3xx` (V3-D39), so third-party packages depend on ranges such as
`tgzr.orgs.contract>=0.302,<0.400`.

**`tools/release.py`.** `check` verifies the workspace: one `{ workspace = true }` source per
member, siblings named without a version, versions from the tag. `fix` rewrites what can be fixed
mechanically. `build --version X.Y.Z` pins every sibling to `==X.Y.Z` in a temporary copy of the
repository, builds every wheel with `uv build --all-packages` and checks each wheel's metadata.
One version thus names one tested combination of packages.

**Checks (V3-D46).** `tgzr.tools.devops ci all` runs the checks on the developer's machine:
workspace, lint, types, skills, schemas, contracts (each module contract imports without the
org), docs and test; `--slow`, `--blender` and `--audit` add more. Releases are made by hand:
build, upload the wheels, then push the tag.

**The org image.** `tgzr.tools.devops image build --version X` builds the Docker image of a
released `tgzr.orgs.org` from `deploy/Dockerfile` (`--push` publishes it); `--local` builds one
from the checkout, and `image smoke` checks an image (init, install a module, migrate, run,
`/health`). An org is one Python service with one database behind a TLS reverse proxy
(`docs/deployment.md`).
"""


SLIDES = [
    Slide(title="Under the hood", render=divider, steps=2, notes=NOTES_DIVIDER),
    Slide(title="One command through the org", render=command_path, steps=5, notes=NOTES_MAP),
    Slide(title="The event store", render=store_concept, steps=3, notes=NOTES_STORE),
    Slide(title="Appending events", render=append_code, steps=2, notes=NOTES_APPEND),
    Slide(title="Followers and projections", render=followers_concept, steps=3, notes=NOTES_FOLLOWERS),
    Slide(title="A projection", render=projection_code, steps=2, notes=NOTES_PROJECTION),
    Slide(title="Reactions, retries and dead letters", render=reactions_concept, steps=3, notes=NOTES_REACTIONS),
    Slide(title="Events are public API", render=public_api_concept, steps=3, notes=NOTES_PUBLIC_API),
    Slide(title="The HTTP API", render=http_api, steps=2, notes=NOTES_HTTP_API),
    Slide(title="Authentication on the org side", render=auth_concept, steps=3, notes=NOTES_AUTH),
    Slide(title="Telemetry", render=telemetry_concept, steps=3, notes=NOTES_TELEMETRY),
    Slide(title="The monorepo and its releases", render=releases, steps=2, notes=NOTES_RELEASES),
]
