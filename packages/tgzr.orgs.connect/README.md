# tgzr.orgs.connect

The client side of a [tgzr.orgs.org](../tgzr.orgs.org) org:

- **`OrgSession`**: the generic client of the org API. It runs commands and
  queries, fetches module pages, pages through the event log and follows it
  live (Server-Sent Events). Typed calls come from module contracts
  (`CommandRef` / `QueryRef` from [tgzr.orgs.contract](../tgzr.orgs.contract)).
- **Token sources**: where a session gets its access tokens.
  - `OrgConnection`: a person signs in with OAuth 2 authorization code + PKCE
    (standalone tools). Tokens are kept in the OS credential store and refreshed.
  - `ClientCredentials`: a service (reactor, integration) authenticates with the
    client id and secret the org issued it (OAuth client credentials grant).
  - `StaticToken`: a token you already have (tests, one-off tools).
  - `agent.AgentTokens`: on desktops, the agent's **token broker** hands out
    tokens to processes it started (native apps, scripts), through
    `agent.AgentLink` (`TGZR_AGENT_URL`, `TGZR_AGENT_SECRET`).
- **`script.current`** (V3-D54): the context of a process the agent started in an
  entity's context (a native app's run): `entity`, `session` (acting as the member),
  and `service(Contract)` (from the service packages installed in its environment, V3-D48).
- **`idempotency_key_for(...)`**: deterministic idempotency keys, so a retried
  reaction is replayed by the org instead of running twice.

## Installation

```bash
uv add tgzr.orgs.connect             # httpx + tgzr.orgs.contract (pydantic)
uv add "tgzr.orgs.connect[keyring]"  # + OS credential store for OrgConnection
```

| Extra     | Adds |
|-----------|------|
| `keyring` | `KeyringTokenStore`, the default store of `OrgConnection` for interactive use |

OpenTelemetry is optional: when `opentelemetry-api` is installed and a span is
current, every request carries its W3C `traceparent`. connect does not depend on it.

## Usage

### Commands and queries with a module contract

A module package's base install is its contract: pydantic models and typed
`CommandRef` / `QueryRef` handles. Depend on it (for example `acme.tickets`)
and call the org through it:

```python
from acme_tickets import contract  # CommandRef / QueryRef declared by the module
from tgzr.orgs.connect import ClientCredentials, OrgSession, idempotency_key_for

tokens = ClientCredentials.for_org(ORG_URL, CLIENT_ID, CLIENT_SECRET)
with OrgSession(ORG_URL, tokens) as session:
    result = session.command(
        contract.open_ticket,
        contract.OpenTicket(subject="Fix the build"),
        idempotency_key=idempotency_key_for("mail-gateway", message_id),
    )
    print(result.aggregate_id, result.position, result.replayed)

    rows = session.query(contract.open_tickets, contract.TicketFilter())  # list[TicketRow]
    answer = session.query_response(contract.open_tickets, min_position=result.position)
    print(answer.position, answer.result)
```

- The payload and params are validated by the contract's models before anything is sent.
- `command(...)` on an existing aggregate needs `aggregate_id=`; `expected_version=`
  refuses the command if the aggregate moved on.
- `query(...)` with a `QueryRef` parses the result into the declared result
  type. With a plain name (`session.query("tickets.open_tickets", {...})`) it
  returns the raw JSON.
- `min_position=` makes the org wait until the query's projections have caught
  up to that position (read your writes).

`session.page(ns, name)`, `session.info()` and `session.me()` return the JSON
documents of `GET /pages/{ns}/{name}`, `GET /info` and `GET /me`.

### Errors, retries and idempotency

- **Errors:** every error answer raises `ProblemError` from `tgzr.orgs.contract`.
  `err.code` is the stable problem code (`permission_denied`, `rejected`, `conflict`...),
  `str(err)` is the detail, written for a person, and `err.problem.get("permission")`
  reads the extra members.
- **Expired tokens:** a 401 makes the session ask its token source for a new
  token once, then retry the request.
- **Network errors** (and 429/503 answers) are retried with backoff
  (`retries=3`) only when repeating the request is safe:
  - queries and reads are always retried;
  - a command is retried only when it carries an `idempotency_key`. The org
    then replays the first result (`result.replayed`) instead of running the
    command twice.

  Without a key, a command that failed on the network may or may not have run.
- **Deriving keys:** reactors and agents derive the key from what caused the
  call: `idempotency_key_for(reactor_name, event.event_id)`.

### Following the log

```python
stream = session.stream(event_types=["tickets.Ticket.Opened"], last_event_id=saved_position)
for event in stream:  # StoredEvent, in log order
    handle(event)
    save(stream.position)
```

- **Start points:**
  - `last_event_id=` resumes after a saved position;
  - `after=` does the same for a first connection;
  - with neither, the stream starts at the org's current head (new events only).
- **Filters:** `event_types`, `stream_types`, `stream_ids` and `access_objects`.
- **Position:** `stream.position` is the last position reached. It includes the
  org's checkpoints past events you may not see or did not ask for.
  `on_checkpoint=callback` is called when the position moves without an event.
- **Reconnects:** after a dropped connection the stream reconnects with
  `Last-Event-ID` and backoff, so no event is missed or repeated. When the
  token expires, it reconnects at once with a fresh token.
- **Revoked access** (a suspended member, a removed service) raises
  `AccessRevoked`, with the position to resume from once access is restored.
- **Stopping:** `stream.close()`, a `with` block, or breaking out of the loop.

`session.events(after=0, limit=100, event_types=[...])` reads one page of the
log instead (`GET /events`).

### Services: client credentials

A service registered on the org (`tgzr.orgs.org services create <name>`) gets
a client id (`tgzr-svc-...`) and a secret issued by the org (V3-D55).
`ClientCredentials.for_org(org_url, client_id, secret)` exchanges them at the
org's `POST /services/token` for short org-signed tokens; any other client id
is refused. `ClientCredentials(client_id, secret, issuer=...)` or `token_url=`
talks to an OAuth token endpoint you name (an org-to-org link uses it). The
token is cached until shortly before it expires, and fetched under one lock.

### People: PKCE sign-in

```python
from tgzr.orgs.connect import OrgConnection, OrgSession

conn = OrgConnection("https://org.acme.example")
conn.login()  # opens the browser once; tokens kept in the keyring
session = OrgSession(conn.org_url, conn)

conn.userinfo()  # the provider's OIDC UserInfo: name, email, picture...
conn.logout()  # forget this org's tokens
```

- **Org settings:** `login()` reads the identity provider, the public client id
  and the scopes from the org's `/info`, so an app only needs the org URL.
- **Token stores:** without the keyring extra, pass `token_store=MemoryTokenStore()`
  or your own store. `KeyringTokenStore(scope=...)` keeps separate sign-ins per scope
  (the agent passes its home folder, V3-D87).
- **Refresh:** `access_token()` refreshes under one lock per org in the process.
  `invalidate()` forgets a refused access token and keeps the refresh token.
- **Desktop apps:** in V3, desktop apps will get tokens from the agent's broker
  instead (milestone M4). The agent itself uses this sign-in code.
- **Low-level pieces:** `pkce_pair()`, `discover(issuer, http)`,
  `token_request(meta, form, http)` and `native_login(...)` are exported for
  apps that drive the flow themselves.
- **Errors:** `LoginError` is raised when sign-in fails, when no tokens are
  stored ("call login()"), or when a token endpoint refuses a client.

## Development

This package lives in `packages/tgzr.orgs.connect` of the tgzr.core monorepo.
Work from the repository root:

```bash
uv sync --all-packages
uv run pytest packages/tgzr.orgs.connect
```

The unit tests use `httpx.MockTransport`, with no server. The end-to-end tests
against a live org live in `tgzr.orgs.org` (`tests/test_org_connect.py`).

## Versioning

Every tgzr.core package has the same version, taken from the repository's git
tag (`vX.Y.Z`) through [hatch-vcs](https://github.com/ofek/hatch-vcs) (lockstep,
V3-D3); there are no per-package tags. It is written to
`src/tgzr/orgs/connect/_version.py` at build or install time, and that file is
not committed. Releases are made with `tools/release.py` at the repository root.

## Related packages

- [`tgzr.orgs.org`](../tgzr.orgs.org): the org itself.
- [`tgzr.orgs.contract`](../tgzr.orgs.contract): envelopes, problems, `CommandRef` / `QueryRef`, `StoredEvent`.
