# tgzr.orgs.connect

Client-side helpers for talking to a [tgzr.orgs.org](../tgzr.orgs.org) org:
the parts of a connection that the OpenAPI document cannot describe.

- **Sign-in for desktop apps**: `OrgConnection.login()` runs the OAuth 2
  authorization code flow with PKCE for native apps (RFC 8252 / RFC 7636). It
  uses a loopback redirect on `127.0.0.1` with a random port, and opens the
  system browser once.
- **Token storage**: `KeyringTokenStore` keeps tokens in the operating system's
  credential store, one entry per org URL, so one client can be connected to
  several organizations' orgs at once. `MemoryTokenStore` is for tests and
  short-lived scripts.
- **Resumable subscriptions**: `OrgConnection.subscribe()` wraps the org's
  `/subscribe` WebSocket and resumes from the last position after a
  disconnect, so events are neither missed nor repeated.
- **Headless processes**: `OrgConnection(url, api_token="tgzr_...")` uses a
  org API token (from `tgzr.orgs.org tokens create`) instead of signing in. No
  browser, keyring or identity provider is involved.

Typed API calls (module commands and queries) come in milestone M2, with typed
module contracts and `OrgSession`. The generated client SDK `tgzr.orgs.client`
is not part of tgzr.core (V3-D10), so `OrgConnection.client()`, which returns
one of its clients, does not work here and is going away in M2.

## Installation

```bash
uv add tgzr.orgs.connect             # core: httpx + websockets
uv add "tgzr.orgs.connect[keyring]"  # + OS credential store
```

| Extra     | Adds                                                     |
|-----------|---------|
| `keyring` | `KeyringTokenStore`, the default store of `OrgConnection` for interactive use |

## Usage

### Interactive (a desktop app)

```python
from tgzr.orgs.connect import OrgConnection

conn = OrgConnection("https://org.acme.example")
conn.login()  # opens the browser once; tokens kept in the keyring
print(conn.info())  # GET /info: organization name, modules, OIDC settings

token = conn.access_token()  # a valid access token, refreshed as needed

conn.userinfo()  # the provider's OIDC UserInfo: name, email, email_verified, picture...
conn.logout()  # forget this org's tokens
```

`login()` reads the identity provider, the public client id and the scopes from
the org's `/info`, so the only thing an app needs to know is the org URL.

### Headless (a reactor, a script, CI)

```python
import os
from tgzr.orgs.connect import OrgConnection

conn = OrgConnection("https://org.acme.example", api_token=os.environ["TGZR_API_TOKEN"])
print(conn.info())
```

An API token carries the roles it was created with. Create one with
`tgzr.orgs.org tokens create` on the org, or on the admin UI's Tokens page. The
token is shown once; the org only keeps its SHA-256.

### Following events

```python
for event in conn.subscribe(event_types=["tasks.Task.Created"]):
    print(event["position"], event["event_type"], event["aggregate_id"])
```

`subscribe()` remembers the last position it delivered and resumes from there
when the connection drops. `after=<position>` starts from a stored checkpoint,
and `after=None` starts at the org's current head (new events only).
`on_position=callback` reports positions the stream moved past without yielding
an event: the starting head, and checkpoints past filtered-out events. Saving
both lets a consumer resume exactly. Without the keyring extra, pass
`token_store=MemoryTokenStore()` or your own store.

### Low-level pieces

`pkce_pair()`, `discover(issuer, http)`, `token_request(meta, form, http)` and
`native_login(...)` are exported for apps that drive the flow themselves.
`LoginError` is raised when sign-in fails, when no tokens are stored
("call login()"), or when the org rejects an API token.

## Development

This package lives in `packages/tgzr.orgs.connect` of the tgzr.core monorepo.
Work from the repository root:

```bash
uv sync --all-packages
uv run pytest packages/tgzr.orgs.connect
```

The end-to-end tests of this package run against a live org, so they live in
`tgzr.orgs.org` (`tests/test_org_connect.py`): `uv run pytest packages/tgzr.orgs.org`.

## Versioning

Every tgzr.core package has the same version, taken from the repository's git
tag (`vX.Y.Z`) through [hatch-vcs](https://github.com/ofek/hatch-vcs) (lockstep,
V3-D3); there are no per-package tags. It is written to
`src/tgzr/orgs/connect/_version.py` at build or install time, and that file is
not committed. Releases are made with `tools/release.py` at the repository root.

## Related packages

- [`tgzr.orgs.org`](../tgzr.orgs.org): the org itself.
- Typed module contracts, `OrgSession` and an example reactor using an API
  token come in milestone M2.
