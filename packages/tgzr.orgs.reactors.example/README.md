# tgzr.orgs.reactors.example

A **reactor** reacts to what happens on a tgzr org without being installed on it. It runs anywhere that can reach the org: it follows the org's events, decides what to do, and calls module commands through the org's public API, like a desktop app does.

This package is a working reference built on [`tgzr.orgs.reactors.sdk`](../tgzr.orgs.reactors.sdk), which holds the reusable part: the loop, the checkpoint, the dead letters, automatic idempotency keys, the settings and the `check`/`run`/`dead-letters` commands. Copy this package, keep `config.py` and `cli.py`, and replace `rules.py` with your own rules. The SDK's `tgzr-org-reactor` agent skill explains how to write them.

| | Module reaction (on the org) | Reactor (this package) |
| --- | --- | --- |
| Installed | as a module, by the org's operator | nowhere: a process with client credentials |
| Identity | the module (`org\|reaction:<ns>.<name>`) | a service of the org (`<issuer>\|<client id>`) |
| Permissions | its own module's (`<ns>:*`) | whatever the service's roles grant |
| Delivery | exactly once (same transaction as its position) | at least once, applied once thanks to idempotency keys |
| Reads | its own projections, directly | the modules' queries, over HTTP |
| Good for | the module's own invariants | glue between modules, organization-specific automation, integrations |

## The example rules

`src/tgzr/orgs/reactors/example/rules.py` uses only the org's `entities` builtin and the first-party `directory` and `tasks` modules. Tasks are `task` **entities** (created through `entities.Entity.create`, under a `project` entity); the `tasks` module adds the `tasks.Assignment` extension of a task entity (its assignee, and whether it is done), keyed by the entity's id.

1. **Onboarding task.** When `directory.Person.Registered` arrives, create the task entity "Onboard \<name\>" under the project `ONBOARDING_PROJECT`, then assign it to that person.
2. **Auto-assign triage.** When `entities.Entity.Created` arrives for a `task` entity and the task has no assignee on the board, assign it to `TRIAGE_ASSIGNEE_ID`.
3. **Completion log.** When `tasks.Assignment.Completed` arrives, log it. This rule only listens and sends no command.

The rules call the org through typed handles from the contracts: `entities.create_entity` (`tgzr.orgs.contract.builtins.entities`), and `tasks.assign_task` and `tasks.board` (`tgzr.orgs.modules.tasks.contract`, without the module's `[org]` extra).

## Run it

You need an org running with the `directory` and `tasks` modules, and a `project` entity to hold the onboarding tasks (create one in the desktop client and copy its id).

1. **Register the reactor as a service** of the org, with a role that grants only what its rules need (`directory:read`, `entities:read`, `entities:write`, `tasks:read`, `tasks:write`). On the org host:

   ```sh
   uv run tgzr.orgs.org services create onboarding-reactor --role reactor
   ```

   or from the admin UI's Services page. The org obtains an identity provider client for the service through its IdP adapter. With the manual adapter it tells you what to create at the provider, and you pass the client id with `--client-id`. The client secret is shown **once**.

2. **Configure the reactor:**

   ```sh
   cp .env.example .env && chmod 600 .env
   # set TGZR_REACTOR_ORG_URL, TGZR_REACTOR_CLIENT_ID and TGZR_REACTOR_CLIENT_SECRET,
   # TGZR_REACTOR_ONBOARDING_PROJECT to the project entity's id,
   # and TGZR_REACTOR_TRIAGE_ASSIGNEE_ID to a person id from the directory
   ```

   Without the client id and secret the reactor refuses to start and says what to set. Without `ONBOARDING_PROJECT`, every command (`check` included) refuses to start and names it.

3. **Check, then run:**

   ```sh
   uv run tgzr.orgs.reactors.example check   # who the org says we are, missing permissions, missing modules
   uv run tgzr.orgs.reactors.example run     # until Ctrl-C or SIGTERM
   ```

   `check` prints something like this:

   ```
   org     http://127.0.0.1:8080
   actor   https://id.acme.example|onboarding-reactor  (service)
   roles   reactor
   ok       directory:read   for onboarding_task
   ok       entities:read    for triage
   ok       entities:write   for onboarding_task
   ok       tasks:read       for completion_log, onboarding_task, triage
   ok       tasks:write      for onboarding_task, triage
   ready
   ```

4. Register a person in the desktop client: an "Onboard …" task appears on the tasks board under the project, created and assigned by the service.

To stop the reactor for good, remove its service on the org (`tgzr.orgs.org services remove <id>`). Its calls are refused at once and its event stream ends with "access revoked". The reactor then exits with an error instead of retrying.

## How it works

### 1. Authenticate with client credentials

A reactor has no person to sign in through a browser. It is a service principal (V3-D12): the SDK builds `ClientCredentials.for_org(org_url, client_id, client_secret)` from `tgzr.orgs.connect`, which reads the identity provider and the org's audience from `/info`, gets a token from the provider's token endpoint, and refreshes it before it expires. The service's roles are resolved on every request, exactly as for a member.

At start-up the reactor calls `GET /me`. Bad credentials stop it immediately with a clear message, instead of failing on the first event hours later. It also learns its own actor, `<issuer>|<client id>`, which every event it causes carries.

### 2. Follow the event types your rules handle

The SDK opens `GET /events/stream` (Server-Sent Events) for the rules' event types, and resumes with `Last-Event-ID` after a dropped connection or an expired token. The org filters the stream in two ways:

- by event type: you receive only what you asked for;
- by access: an event is delivered only if the service may read it.

A missing read permission means silence, not an error, and `check` is there to catch it.

### 3. Remember where you are (checkpoints)

The org does not track subscribers; the subscriber keeps its own position. The SDK saves the last position in `reactor-state.json`, atomically, never backwards, after every rule is done with an event. The file also records the org's URL (`{"org": "https://org.acme.example", "position": 42}`), and `run` refuses a state file written for another org. Give each org its own `TGZR_REACTOR_STATE_FILE`.

- **First run:** `START=head` (default) handles only new events; `START=beginning` processes the whole history.
- The org's checkpoint comments move the position past events the reactor does not receive, so a quiet reactor does not rescan the log after a restart.

### 4. Duplicated events apply once (idempotency keys)

An event can reach a rule twice: a crash between "handled" and "saved", a lost response, a replay from an older position, a retried dead letter. Every `ctx.command(...)` carries an `Idempotency-Key` derived from the reactor's name, the rule's name, the event id and the index of the call within the rule. The second time, the org recognizes the key and answers with the first result (`replayed: true`) instead of running the command again. `entities.Entity.create` is not idempotent by itself, yet rule 1 creates each onboarding task once: the replayed create answers with the first task's id, so the replayed assignment (its own key) targets that same task.

What this asks of a rule: send the same commands, in the same order, with the same payloads, each time it sees the same event. The org keeps keys for 7 days, so a full replay of older history runs again. Run **one instance** per service and state file.

### 5. Read projections at the event's position (read-your-writes)

```python no-check
ctx.query(tasks.board, tasks.BoardParams(include_done=True), min_position=event.position)
```

Projections follow the log asynchronously. `min_position` makes the org wait until the query's projection has processed the log up to that position. If the projection is still behind after the wait, the org answers `projection_lagging`, and the reactor retries.

- **Rule 1** needs this wait, because `tasks.Assignment.assign` is rejected until the tasks module has seen that person.
- **Rule 2** needs it because `entities.Entity.Created` says nothing about the assignment: whoever creates a task usually assigns it right after, with a second command. The rule can't decide from the event alone and reads the board as of (at least) that position.

### 6. Retry, park or stop

| Outcome | When | What the reactor does |
| --- | --- | --- |
| returns | done | next event |
| `Skip` | nothing to do, or a domain rule refused (`rejected`) | logs it, then next event |
| `Fatal` | 401/403: bad credentials, missing permission, service removed | stops; a person must fix the configuration |
| org unavailable | network error, 429, 502-504, lagging projection | retries with backoff until it works |
| any other exception | a bug, a command the org keeps refusing | retries `MAX_ATTEMPTS` times, then parks the event in `reactor-dead-letters.json` and moves on |

Parked events are listed, retried (with the same idempotency keys) or dropped by an admin:

```sh
uv run tgzr.orgs.reactors.example dead-letters list
uv run tgzr.orgs.reactors.example dead-letters retry [EVENT_ID ...]
uv run tgzr.orgs.reactors.example dead-letters drop EVENT_ID ...
```

### 7. Don't feed yourself

A rule that reacts to an event type its own commands emit can loop. Rule 2 reacts to `entities.Entity.Created`, and rule 1 creates task entities. Here it's harmless, because onboarding tasks are already assigned. Rule 2 still skips events whose `actor` is the reactor's own, `ctx.actor`, as a general guard.

## Write your own rule

```python no-check
@reactor.on("directory.Person.Archived", needs=["tasks:read", "tasks:write"])
def close_onboarding(ctx: Context[Settings], event: StoredEvent) -> None:
    params = tasks.BoardParams(assignee_id=event.stream_id)
    for task in ctx.query(tasks.board, params, min_position=event.position):
        if task.code.startswith("onboard-"):
            ctx.command(tasks.complete_task, aggregate_id=task.id)
```

- **Events** are `StoredEvent`s (`tgzr.orgs.contract`): `position`, `event_id`, `event_type`, `stream_type`, `stream_id`, `actor`, `occurred_at`, `traceparent` and `data` (the event class's fields, see `/modules` for the event types and their schemas).
- **Commands** go through `ctx.command(name_or_ref, payload, aggregate_id=...)`: the idempotency key is added for you. Errors are `ProblemError`s with a stable `code` (`rejected`, `conflict`, `permission_denied`...).
- **Permissions:** list in `needs=` what the rule reads and calls, so `check` can report any the service lacks.
- **Personal data** (for example a person's name) can be `null` if the person was erased. Never copy it somewhere the org can't erase it, such as logs, files or other systems, unless your organization has accepted that.

## Tests

```sh
uv run pytest packages/tgzr.orgs.reactors.example
uv run pytest packages/tgzr.orgs.org/tests/test_reactor_e2e.py
```

`tests/test_rules.py` runs the rules and the loop against a fake org (`rx_fakes` from the SDK's tests, on `httpx.MockTransport`) with a fake `entities` create and a fake tasks module. `packages/tgzr.orgs.org/tests/test_reactor_e2e.py` runs this reactor against a live org with a registered service, and checks that a duplicated event creates and assigns the onboarding task once (the org replays the idempotent commands).

## Versioning

The version comes from the repository's git tag through hatch-vcs (V3-D3), written to `src/tgzr/orgs/reactors/example/_version.py` at build or install time (not committed).
