---
name: tgzr-orgs-connections
description: Work with the tgzr Orgs Connections app (tgzr.edge.nice_apps.orgs_connections), the NiceApp that lists the orgs of a tgzr home and adds, opens, stops, signs in to or out of them through the local agent. Use when giving an org's members the Orgs Connections app, when opening another org's client from code running in a tgzr client, or when changing how org clients are listed or started from inside a client.
---

# The Orgs Connections app (tgzr.edge.nice_apps.orgs_connections)

A tgzr org client shows one org. In the TGZR desktop the **org rail** lists
every org of the home, so this app is for the cases without a rail:
`tgzr --single` (one org, no rail) and `tgzr --web` (development, clients in
browser tabs). Its page `/apps/orgs_connections` shows one card per org: a
click on the org opens it (no Open button), and a ⋮ menu: **Open in new window** (desktop only),
**Open in browser**, **Sign in** or **Sign out** (whichever applies; both when
the agent cannot read its keyring), **Stop** (a running client, not this one); and a
form to add an org.

Everything goes through the local agent's API (client API 4,
`app.context.agent`). The app never starts a launcher subprocess and never
reads a process's output.

| Action | Agent call |
|---|---|
| list the orgs, their client state, attention badge and `signed_in` | `GET /clients` |
| Open in the desktop (and Add) | none: the Host service opens `tgzr://<org host>`; the desktop shows the org and starts its client (a new org joins the rail and the home) |
| Open in new window | the Host service opens `tgzr://<org host>?window=new` (a pop-out) |
| Open in browser (and Open outside the desktop) | `POST /clients/{org}/start` → `launch_url`, opened with the Host service |
| Stop | `POST /clients/{org}/stop` |
| Sign in / Sign out | `POST /signin`, `POST /signout` (the agent's token broker) |

When the agent refuses an action to a client process (403), the page says to
use the TGZR window or the `tgzr` command instead.

## Giving it to an org's members

It is deployed like any NiceApp: a module's `edge_requirements` returns it
for the clients that should have it, and it lands in the org's UI lock:

```python
from tgzr.orgs.org.modules import Module


def edge_plugins(edge) -> list[str]:
    return ["tgzr.edge.nice_apps.orgs_connections"]


module = Module("studio", "1.0.0", publisher="acme", edge_requirements=edge_plugins)
```

## Opening another org from your own app

In the desktop, open the org's deep link with the Host service: the desktop
shows the org in its window (add `?window=new` for a window of its own):

```python
from urllib.parse import urlsplit

host.get().open(f"tgzr://{urlsplit(url).netloc}")
```

Elsewhere (`tgzr --web`), ask the agent to start the org's client, then open
the link with the Host service (a browser tab; in the desktop, the system browser):

```python
from nicegui import run
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.host import Host

app = NiceApp("acme", client_api=">=4,<5")
host = app.require(Host)


async def open_org(url: str) -> None:
    answer = await run.io_bound(app.context.agent.start_client, url, "browser")
    host.get().open(answer["launch_url"])
```

`app.context.agent` is `None` when the client was not started by TGZR
(development without the agent): check it first in code that may run there.

## Testing

The page's actions are `tgzr.edge.nice_apps.orgs_connections.app.actions`
(an `Actions` dataclass of blocking callables); tests replace them, or run
the real ones against a fake agent API (an `httpx.MockTransport` behind
`tgzr.edge.agent.client.AgentClient`).
