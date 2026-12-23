# tgzr.orgs.reactors.sdk

Helpers for **reactors**: external processes that react to what happens on a
tgzr org. A reactor is a **service** of the org: it authenticates with OAuth
client credentials, follows the org's events over Server-Sent Events, and
calls module commands and queries through
[`tgzr.orgs.connect`](../tgzr.orgs.connect)'s `OrgSession`.

Depend on it in your reactor project:

```sh
uv add tgzr.orgs.reactors.sdk     # brings tgzr.orgs.connect and tgzr.orgs.contract
uv add --dev tgzr.tools.devops
uv run tgzr.tools.devops skills sync
```

## Agent skill

This package ships the `tgzr-org-reactor` skill
([`agent_skills/tgzr-org-reactor/SKILL.md`](src/tgzr/orgs/reactors/sdk/agent_skills/tgzr-org-reactor/SKILL.md)).
The sync above copies it into your project's `.claude/skills/` and
`.agents/skills/`, at the version you installed. `tests/test_agent_skills.py`
checks that the skill's tgzr imports still resolve.

## Helpers

```python no-check
from tgzr.orgs.reactors.sdk import Context, DeadLetters, Fatal, Reactor, ReactorSettings, Skip
from tgzr.orgs.reactors.sdk.cli import reactor_main
```

| | |
|---|---|
| `ReactorSettings` | `ORG_URL`, `CLIENT_ID`, `CLIENT_SECRET` (optional `TOKEN_URL`, `ISSUER`, `AUDIENCE`, `SCOPE`), `STATE_FILE`, `DEAD_LETTER_FILE`, `START`, `MAX_ATTEMPTS`, `BACKOFF_START`, `BACKOFF_MAX` from the environment and `.env` (prefix `TGZR_REACTOR_`); subclass it for your rules' settings. `token_source()` refuses clearly (`MissingCredentials`) without credentials |
| `Reactor` | register rules with `@reactor.on(event_type, needs=[...])`; `run()` follows the log, dispatches, retries, parks and checkpoints |
| `Context` | what a rule gets: `command()` with an automatic idempotency key, `query()`, `session`, `settings`, `event`, `actor`, `me`, `log` |
| `Skip`, `Fatal` | rule outcomes: nothing to do, or stop the reactor |
| `Checkpoint` | the last handled position and its org, saved atomically, never backwards |
| `DeadLetters` | the events a rule kept failing on, parked to be listed, retried or dropped |
| `reactor_main()`, `check()` | the `check`, `run` and `dead-letters list/retry/drop` commands of a reactor |

## How it works

- **Credentials:** the org admin registers the reactor with
  `tgzr.orgs.org services create <name>`, grants it relations
  (`org:self#reactor@service:<client id>`, entity relations) and hands over the
  client id and secret the org issued. `ClientCredentials.for_org` exchanges
  them at the org's `POST /services/token` and refreshes the token before it
  expires.
- **Events:** `GET /events/stream` (SSE), filtered by the rules' event types,
  resumed with `Last-Event-ID` after a dropped connection. Rules get
  `StoredEvent`s.
- **Idempotency (V3-D7):** every `ctx.command(...)` carries an
  `Idempotency-Key` derived from (reactor name, rule name, event id, index of
  the call within the rule run). A duplicated or replayed event sends the same
  keys, and the org replays the first results instead of running the commands
  twice (`result.replayed`).
- **Checkpoint:** saved after every rule is done with an event.
- **Failures:** an unavailable org (network, 429, 502-504, lagging
  projection) is retried until it works; 401/403 or revoked access stops the
  reactor; any other error is retried `MAX_ATTEMPTS` times, then the event is
  parked for that rule in the dead-letter file and the reactor moves on
  (V3-D6). `dead-letters retry` runs the rule again with the same keys.
- **Traces:** with `opentelemetry-api` installed, a rule runs in the event's
  `traceparent`, which its commands carry to the org.

[tgzr.orgs.reactors.example](../tgzr.orgs.reactors.example) is a complete
reactor built on it.

## Tests

```sh
uv run pytest packages/tgzr.orgs.reactors.sdk
```

`tests/rx_fakes.py` is a fake org on `httpx.MockTransport` (commands with
idempotency replay, queries, SSE), also used by the example's tests.

## Versioning

The version comes from the repository's git tag through hatch-vcs (V3-D3),
written to `src/tgzr/orgs/reactors/sdk/_version.py` (not committed).
