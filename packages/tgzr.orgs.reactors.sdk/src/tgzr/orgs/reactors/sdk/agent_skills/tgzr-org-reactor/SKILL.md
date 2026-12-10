---
name: tgzr-org-reactor
description: Write a tgzr reactor with tgzr.orgs.reactors.sdk, an external process that authenticates to a tgzr org as a service (a credential issued by the org, V3-D55), follows its events over Server-Sent Events and calls module commands and queries through tgzr.orgs.connect.OrgSession, with automatic idempotency keys and dead letters. Use when automating or integrating a tgzr org from outside (glue between modules, organization-specific rules, external systems), when writing reactor rules, or when choosing between a reactor and a module reaction.
---

# Writing a tgzr reactor

A **reactor** reacts to what happens on an org without being installed on
it. It runs anywhere that can reach the org: it follows the org's events,
decides what to do, and calls module commands through the org's public API,
like a desktop app does.

`tgzr.orgs.reactors.sdk` gives you the loop (subscribe over SSE, dispatch,
retry, park, checkpoint), automatic idempotency keys, the settings, and the
`check`, `run` and `dead-letters` commands. You write the rules.
[tgzr.orgs.reactors.example](https://github.com/tgzr-org/tgzr.core/tree/main/packages/tgzr.orgs.reactors.example)
is a complete reactor built on it.

## Reactor or module reaction?

| | Module reaction (`tgzr-org-module`) | Reactor |
| --- | --- | --- |
| Installed | as a module, by the org's operator | nowhere: a process with client credentials |
| Identity | the module | a **service** of the org (`<issuer>\|<client id>`) |
| Permissions | its own module's (`<ns>:*`) | whatever the service's roles grant |
| Delivery | exactly once | at least once, made effectively once by idempotency keys |
| Reads | its own projections, directly | the modules' queries, over HTTP |
| Good for | the module's own invariants | glue between modules, organization-specific automation, integrations |

## Project

```toml
[project]
name = "acme.onboarding_reactor"
dependencies = [
    "tgzr.orgs.reactors.sdk",   # brings tgzr.orgs.connect and tgzr.orgs.contract (with the entities builtin)
    "tgzr.orgs.modules.tasks",  # the tasks contract only (no [org] extra)
]

[project.scripts]
"acme.onboarding_reactor" = "acme_onboarding_reactor.cli:main"

# The hub lists it as a reactor (V3-D42), with the command that runs it
# (uvx --from <package>==<version> <first console script>).
[project.entry-points."tgzr.orgs.reactors"]
onboarding = "acme_onboarding_reactor.cli:main"
```

Add a `tgzr_hub_data.toml` next to the package's `__init__.py` (title, tagline,
provides, a documentation link to set it up): the hub advertises the reactor
to members and admins, never installs it. Without hub data it is not listed. `uvx tgzr.tools.devops hub-data
check` shows what it will show.

Three modules: `config.py` (settings), `rules.py` (the rules), `cli.py`.

```python
# config.py: every setting is also TGZR_REACTOR_<NAME> in the environment or .env
from tgzr.orgs.reactors.sdk import ReactorSettings


class Settings(ReactorSettings):  # ORG_URL, CLIENT_ID, CLIENT_SECRET, STATE_FILE... come from the base
    onboarding_project: str  # required: the project entity the tasks go under
    onboarding_title: str = "Onboard {name}"
```

```python
# rules.py
from tgzr.orgs.contract import ProblemCode, ProblemError, StoredEvent
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.modules.tasks import contract as tasks
from tgzr.orgs.reactors.sdk import Context, Reactor, Skip

from acme_onboarding_reactor.config import Settings

# The name is part of every idempotency key: keep it stable (your package name).
reactor: Reactor[Settings] = Reactor("acme.onboarding_reactor")


@reactor.on("directory.Person.Registered", needs=["directory:read", "entities:write", "tasks:read", "tasks:write"])
def onboarding_task(ctx: Context[Settings], event: StoredEvent) -> None:
    person_id = event.stream_id
    title = ctx.settings.onboarding_title.format(name=event.data.get("name") or "new person")
    # Wait until the tasks projection has seen the event (read your writes).
    ctx.query(tasks.board, tasks.BoardParams(assignee_id=person_id), min_position=event.position)
    # Tasks are `task` entities; the tasks module's `tasks.Assignment` extension
    # (keyed by the entity id) holds the assignee. Two commands, two automatic keys:
    # on a replay the create answers with the first entity's id.
    task = entities.CreateEntity(
        type="task", code=f"onboard-{person_id[:8]}", name=title, parent_id=ctx.settings.onboarding_project
    )
    try:
        result = ctx.command(entities.create_entity, task)
        ctx.command(tasks.assign_task, tasks.AssignTask(person_id=person_id), aggregate_id=result.aggregate_id)
    except ProblemError as e:
        if e.code in (ProblemCode.REJECTED, ProblemCode.NOT_FOUND):
            raise Skip(f"refused: {e}") from e
        raise
    ctx.log.info("%s %r", "already created" if result.replayed else "created", title)
```

**Typed rules:** `reactor.on` also takes **event classes** (a `DomainEvent` with a `TOPIC`, from a
module's contract): the rule gets the event validated into that class (upcast first), with the
stored metadata in `event.stored` (`position`, `actor`, `occurred_at`...). Mix names and classes
freely; any other argument is a `TypeError`.

```python no-check
from tgzr.orgs.modules.entity_collections import contract as ec


@reactor.on(ec.MembersAdded, needs=["entity_collections:read"])
def added(ctx: Context[Settings], event: ec.MembersAdded) -> None:
    ctx.log.info("%d added to %s at %s", len(event.members), event.collection_id, event.stored.position)
```

Elsewhere (a client's `@app.on_org_events`), `tgzr.orgs.contract.typed(stored, cls)` does the same.

```python
# cli.py
from tgzr.orgs.reactors.sdk import Reactor
from tgzr.orgs.reactors.sdk.cli import reactor_main

from acme_onboarding_reactor.config import Settings


def load_reactor() -> Reactor[Settings]:
    from acme_onboarding_reactor.rules import reactor  # imported after logging is set up

    return reactor


def main(argv: list[str] | None = None) -> None:
    reactor_main(load_reactor, Settings, prog="acme.onboarding_reactor", argv=argv)
```

`reactor_main` accepts `notes=fn(settings)` to print extra lines in `check`
(e.g. a rule turned off by its settings).

## Running it

1. **The org admin registers the reactor as a service:** `tgzr.orgs.org
   services create onboarding --role reactor` (or the admin UI's Services
   page). Give it a role with only what its rules need (`needs=`). The org
   issues its credential (V3-D55): a client id `tgzr-svc-...` and a secret shown
   **once**. Nothing is configured in the identity provider; the reactor
   exchanges the credential at the org's `POST /services/token` for short tokens
   signed by the org (`ClientCredentials.for_org` does it). Rotate with
   `services rotate <id>`: the old secret stops working at once.
2. Put `TGZR_REACTOR_ORG_URL`, `TGZR_REACTOR_CLIENT_ID` and
   `TGZR_REACTOR_CLIENT_SECRET` in a `chmod 600` `.env`, never in code. The
   reactor refuses to start without them, and names what to set.
3. `uv run acme.onboarding_reactor check`: it shows who the org says the
   reactor is, any permission the rules need that the service lacks, and any
   event type no installed module emits. Then `... run` (until Ctrl-C or SIGTERM).

Removing the service on the org stops the reactor: its calls are refused at
once and its stream ends with "access revoked"; `run` exits with an error.

Org API tokens (`tgzr_...`, `TGZR_REACTOR_API_TOKEN`) and the generated SDK
(`tgzr.orgs.client`) no longer exist: use client credentials and `ctx.command` /
`ctx.query`.

### Declared, watched and deployed by the org

- **Declare it** (an admin, from an accepted publisher, acting as a registered service):
  `tgzr.orgs.org reactors declare deadline-bridge --package acme.bridge --version 1.2.0
  --publisher acme --service <service id> [--placement lan|org|external]`.
- **Heartbeats:** with `TGZR_REACTOR_NAME=deadline-bridge` the SDK posts the reactor's
  position and `TGZR_REACTOR_REACTOR_VERSION` every 30 s (`TGZR_REACTOR_HEARTBEAT_SECONDS`)
  to `/admin/reactors/<name>/heartbeat`; only its own service may. A failed heartbeat is
  logged, never fatal. `tgzr.orgs.org reactors list` (the `org.reactors` query) shows each
  one's version, events behind and "online" or "offline since".
- **Deploy it:** `tgzr.orgs.org reactors export deadline-bridge --format compose|systemd|winsw
  [--org-url URL] [--index URL]` writes a service definition running `uvx --from
  <package>==<version> <script> run`; the client secret goes in the environment file it names.
- **Supervised reactors (V3-D55):** no secret ever reaches them. The supervisor writes a short
  service token to `TGZR_REACTOR_TOKEN_FILE` (the SDK reads it: no client id or secret needed)
  and refreshes it before it expires; it starts each reactor with `uvx --from
  <package>==<version> <script> run`, restarts it with a backoff, stops it when its declaration
  is removed, and restarts it on a new version. Never more than that (use the exports).
  - `placement: org`: `tgzr.orgs.org reactors supervise [--org-url URL] [--workdir DIR]` next to
    the org; the org mints the tokens itself.
  - `placement: lan`: a person with `org:self#reactor_host` (grant it on the Access page) signs in
    on the machine (`tgzr signin --org URL`) and runs `tgzr reactors enroll --org URL --name
    render-01`: the host gets its own credential (OS keyring). Then `tgzr reactors supervise --org
    URL` (a terminal or a system service) runs the reactors declared `lan`. An admin removes a host
    with `org.Host.remove` (`tgzr.orgs.org` / the API) to cut it off at once.



**Authentication.** `ClientCredentials.for_org` (from `tgzr.orgs.connect`)
reads the identity provider and the org's audience from `/info`, gets a token
from the provider's token endpoint and refreshes it before it expires.
Override with `TGZR_REACTOR_TOKEN_URL`, `TGZR_REACTOR_ISSUER` or
`TGZR_REACTOR_AUDIENCE` if needed. `run` calls `GET /me` first: bad
credentials stop it at once, and `ctx.actor` becomes the service's actor.

**Subscription.** It follows `GET /events/stream` (Server-Sent Events) for
exactly the event types of your rules, and reconnects with `Last-Event-ID`
after a dropped connection or an expired token. The org also filters by
access: an event is delivered only if the service may read it. **A missing read
permission means silence, not an error**, which `check` catches.

**Checkpoint.** The org does not track subscribers. The SDK saves the last
handled position in `STATE_FILE` (default `reactor-state.json`), atomically,
never backwards, with the org's URL, and only once every rule is done with the
event. It refuses a file written for another org. On the first run,
`START=head` (the default) handles only new events, `START=beginning` the
whole log.

**Automatic idempotency keys.** Every `ctx.command(...)` carries an
`Idempotency-Key` derived from (reactor name, rule name, event id, index of
the call in the rule run). When an event comes back (a crash before the
checkpoint, a lost response, a replay, a dead letter retried), the same
commands carry the same keys, and the org answers with the first result
(`result.replayed` is true) instead of running them again. So:
- send the **same commands in the same order with the same payloads** each
  time a rule sees the same event: decide from the event and from queries at
  `min_position=event.position`, never from the clock or random values (the
  org refuses a reused key with a different payload: `idempotency_key_reused`);
- keep the reactor's and the rules' names stable: renaming them changes the keys;
- the org keeps keys for 7 days; a replay of older events runs again, so a rule
  that must survive a full replay also looks before it creates;
- run **one instance** per service, state file and dead-letter file.

**Read at the event's position.** Projections follow the log asynchronously.
Pass `min_position=event.position` to queries about the event: the org waits
until the projection has processed the log up to there, or answers
`projection_lagging` (retried).

**Outcomes.**

| Outcome | When | What the loop does |
| --- | --- | --- |
| the rule returns | done | next rule, next event |
| `raise Skip(...)` | nothing to do; also catch `ProblemError` with `code == "rejected"` for domain refusals | logs it, done |
| `Fatal`, 401, 403, access revoked | bad credentials, missing permission, service removed | **stops**; a person must fix the configuration |
| org unavailable | network error, 429, 502-504, `projection_lagging` | retries with backoff (1 s up to 60 s) **until it works** |
| any other exception | a bug, a command the org keeps rejecting | retries `MAX_ATTEMPTS` times (default 5), then **parks** the event for that rule and moves on |

**Dead letters.** Parked events go to `DEAD_LETTER_FILE` (default
`reactor-dead-letters.json`), with the rule, the error and the attempts. The
reactor logs each one and `check` counts them. Fix the cause, then:

```sh
uv run acme.onboarding_reactor dead-letters list
uv run acme.onboarding_reactor dead-letters retry             # all, or give event ids
uv run acme.onboarding_reactor dead-letters drop <event_id>
```

A retry uses the same idempotency keys, so a command that reached the org the
first time is not run twice.

**Don't feed yourself.** A rule that reacts to an event type its own
commands emit can loop: skip events whose `event.actor == ctx.actor`.

**Traces.** When `opentelemetry-api` is installed and the event carries a
`traceparent`, the rule runs in that trace (a consumer span when an
OpenTelemetry SDK is set up, e.g. with `tgzr.libs.telemetry`), and its commands
carry it to the org.

## Bridges between two orgs

When two orgs must each keep their own copy (contracts, archives), write a
bridge with `tgzr.orgs.reactors.sdk.bridge`:

```python
from tgzr.orgs.reactors.sdk import Bridge, BridgeSettings, BridgeSide, Mirror, MirrorRule

settings = BridgeSettings.from_env()  # TGZR_BRIDGE_A_* and TGZR_BRIDGE_B_*: two clients, two checkpoints
rules = [
    MirrorRule(
        "approvals",
        "p",
        frozenset({"reviews.Review.Approved"}),
        lambda ev: Mirror("archive.Record.add", {"ref": ev.data["review_id"]}),
    )
]
bridge = Bridge(
    "archive-bridge",
    side_p,
    side_a,
    rules,
    personal_fields=schema_personal_fields,  # required: the x-tgzr-personal fields of an event type
    copied_file=Path("bridge-copied.json"),  # the subjects copied, kept across restarts
)
bridge.handle("p", event)  # feed it each side's events
```

- **No echo loops:** events written with the bridge's own identity, or that a
  mirrored command produced, are ignored; `bridge.origin_of(side, event_id)`
  gives the `<CloudEvents source>#<id>` it came from.
- **Idempotency keys** come from the source event id: a replay never mirrors twice.
- **Personal data:** a rule copying a field marked `x-tgzr-personal` raises
  `PersonalDataRefused` unless it declares it (`personal={"email"}`); such a
  rule forwards erasures (`org.Subject.Erased` on the source erases the copy
  through `BridgeSide.erase`). Give the bridge's service `org:subjects:read`
  on the source org so it sees erasures, and a `copied_file` so a restart
  forgets no copied subject. Values are compared (nested ones too): a rule
  that transforms a personal value must declare it.

## Calling the org

- Events are `StoredEvent` (from `tgzr.orgs.contract`): `position`,
  `event_id`, `event_type`, `stream_type`, `stream_id`, `stream_version`,
  `actor`, `app`, `module`, `occurred_at`, `access_object`, `traceparent` and
  `data` (the event class's fields). `to_cloudevent(event, org_url)` gives the
  CloudEvents form for systems outside the org.
- `ctx.command(ref, payload, aggregate_id=..., expected_version=...)`: `ref` is
  a module contract's `CommandRef` (typed, validated before sending) or the
  envelope's command name, `"<stream type>.<command>"` (`"tasks.Assignment.assign"`).
- `ctx.query(ref, params, min_position=...)`: a `QueryRef` (typed result) or
  the query name `"<ns>.<name>"` (`"tasks.board"`, raw JSON result).
- `ctx.session` is the `OrgSession` for anything else (`events()`, `page()`,
  `info()`). `GET /modules` lists every module's commands, queries and event types.
- **Personal data** (a person's name or email) can be `None` if the person
  was erased. Never copy it where the org can't erase it (logs, files, other
  systems) unless your organization has accepted that.

## Tests

Test rules without an org: give `reactor.runner(settings, session)` an
`OrgSession` whose `httpx.Client` has an `httpx.MockTransport` fake org, and
call `runner.handle(event)`; or run the whole loop with
`reactor.run(settings, session=..., stop=...)`. The SDK's `tests/rx_fakes.py`
is such a fake (commands with idempotency replay, queries, SSE), and
`tgzr.orgs.org`'s `tests/test_reactor_e2e.py` runs the example reactor against
a live org.
