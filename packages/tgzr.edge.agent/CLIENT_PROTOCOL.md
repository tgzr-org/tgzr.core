# Managed org client protocol (agent <-> `tgzr.edge.nice_client`)

The contract between the agent's org client manager (`tgzr.edge.agent.clients`)
and the org client process. desktop.md "Managed org clients", V3-D21/D22/D35.

## 1. Spawn

The agent runs, from the org's current UI environment (a lock-hash venv of the
store, `ui_envs` chain; or the `--dev-repo` interpreter):

```
<ui env python> -m tgzr.edge.nice_client --window none [--reload]    # desktop (default; tgzr --reload)
<ui env python> -m tgzr.edge.nice_client --window browser [--reload] # tgzr --web
```

A client row (`GET /clients`, `clients` events) says `"reload": true` when its
client was started with `--reload`.

cwd = the home dir; stdin = null; stdout+stderr appended to
`<home>/agent/logs/client-<org slug>.log` (the last lines are shown on a failed start).

Environment variables (secrets only ever travel here, never in the home):

| Variable | Meaning |
|---|---|
| `TGZR_ORG` | the org URL (normalized, no trailing `/`) |
| `TGZR_HOME` | the home dir |
| `TGZR_AGENT_URL` | the agent API, `http://127.0.0.1:<port>` |
| `TGZR_AGENT_SECRET` | per-process bearer for the agent API (principal kind `process`, attrs `org`, `client="1"`) |
| `TGZR_CLIENT_LINK_SECRET` | the bearer the agent uses on the client's guard `GET /_tgzr/launch-link` (pass it as the guard's `link_secret`) |
| `TGZR_LOCK_HASH` | the UI environment's lock hash (`"dev"` in `--dev-repo` mode) |
| `TGZR_CLIENT_WINDOW` | `none` or `browser` (same as `--window`) |
| `TGZR_DESKTOP` | `1` when a desktop window shows this client (Host kind `desktop`), else unset (Host kind `browser`) |

Tokens: `BrokerTokenSource.from_env()` (`tgzr.edge.agent.client`), i.e.
`GET {TGZR_AGENT_URL}/tokens/<org>?org=<url>`.

## 2. Ready signal

The client binds `127.0.0.1` on a port of its choice (port 0), puts its UI
behind `tgzr.libs.localserver.LocalAccessGuard` (`allowed_hosts=local_hosts(port)`,
`launch_tokens=LaunchTokens()`, `link_secret=$TGZR_CLIENT_LINK_SECRET`,
`link_url=<issues http://127.0.0.1:<port>/?launch=<token>>`), and once it accepts
connections it calls:

```
POST {TGZR_AGENT_URL}/clients/ready
Authorization: Bearer {TGZR_AGENT_SECRET}
{"port": 51234, "pid": 4242, "client_api": "4.0", "version": "0.400"}
-> 200 {"ok": true}
```

Failing at startup (bad plugin, import error...): optionally
`POST /clients/failed {"error": "<plain sentence>"}`, then exit non-zero.

The agent treats as a **failed start** (-> mark the hash failing, fall back once
to the previous UI environment, ui_envs.py): the process exits before `ready`,
`/clients/failed`, or no `ready` within `CLIENT_START_TIMEOUT` (default 90 s;
the agent then kills it). An exit after `ready` is a **crash**: state `crashed`,
the view shows "stopped" with Restart; no fallback.

## 3. The view

The agent gets one-time launch URLs with
`GET http://127.0.0.1:<port>/_tgzr/launch-link` (bearer = link secret) and hands
them to the desktop (`POST /clients/{org}/start` and `/clients/{org}/link` answer
`launch_url`). The desktop loads it in the org's QWebEngine profile; the guard
swaps it for its cookie.

Paths the desktop navigates to inside the client (deep links):

- `tgzr://<org>/<app>/<page>` -> `/<app>/<page>`
- `tgzr://<org>/context/<entity id>` -> `/_tgzr/context/<entity id>`: the client
  sets the context (`manage/context` user document), then redirects to `/`.

Any of them with `window=new` in the query opens in a window of its own (the
rail's Pop out) instead of the main window; the client still gets the same path.

## 4. Stop

`POST http://127.0.0.1:<port>/_tgzr/shutdown` with the link-secret bearer
(optional on the client side: exit cleanly, 200). After 5 s the agent terminates
the process, then kills it.

The client runs in its own process group (a new session on POSIX, a new process
group on Windows). When the agent exits, it stops every client at the same time;
a forced exit (the desktop's Close now, a Ctrl-C) kills the client's whole process
group at once, without this request (V3-D68).

## 5. Host service (DesktopHost)

```
POST {TGZR_AGENT_URL}/clients/host
Authorization: Bearer {TGZR_AGENT_SECRET}
{"op": "notify|set_badge|open|pick_files|pick_folder|reveal|set_title", "args": {...}}
```

| op | args | answer `result` |
|---|---|---|
| `notify` | `title`, `body`, `urgency` | `null` (returns at once) |
| `set_badge` | `count` (int or null) | `null` (kept by the agent: the rail badge) |
| `open` | `target` (http(s) or tgzr:// URL) | `null` |
| `pick_files` | `multiple`, `filters` (list of strings like `"Images (*.png *.jpg)"`) | list of path strings (empty if cancelled) |
| `pick_folder` | - | path string or null |
| `reveal` | `path` | `null` |
| `set_title` | `title` | `null` |

`200 {"result": ...}`; `409 {"error": "no desktop window is attached"}` when
no desktop listens (the client then raises `HostUnavailable` or uses its browser
implementation). Pickers wait for the user (up to 600 s).

## 6. Agent API for the client (its `TGZR_AGENT_SECRET`)

`GET /tokens/<other org>?for_app=<app>` answers for an org this one declares a service connection
to, and only with the token of the person signed in to this org: 401 `not_signed_in` when nobody is
signed in there, 401 `signed_in_as_another` when somebody else is.

**A process belongs to one person** (V3-D94): whoever was signed in when the agent started it.
`GET /person?org=<its own org>` answers `{"person": "<key>"}`, who is signed in now (a key without a
name, the one of the person's folder in the home; `null`: nobody), without the network. Once somebody
else signs in, `GET /tokens/<org>` and `POST /spawn` answer 401 `signed_in_as_another` to the processes
of the first person, their runs do not exist for the second one's client, and the agent starts the org's
client again. A client that meets another person's token (an older agent) must not use it: it asks
`POST /clients/restart` itself.

Besides `/clients/ready|failed|host` and `/tokens/...`, an org client may call
(other spawned processes may not):

| Endpoint | |
|---|---|
| `POST /signin`, `POST /signout` | `{"org": url}` (any org: the Sign in button, Orgs Connections). `POST /signin` then signs in to the orgs its apps use (its service connections), in the same browser tab and without asking anything, after it answered; `"connected": false`: it does not (an app connecting to such an org) |
| `POST /signin/cancel` | `{"org": url}`: stop waiting for the browser; the pending `POST /signin` answers 409 `{"cancelled": true}`, as does one replaced by a newer `POST /signin` for the same org |
| `GET /clients` | the rows below (every org of the home) |
| `POST /clients/{org}/start`, `/stop` | any org (Orgs Connections in `--single` / `--web`) |
| `POST /clients/overlay` | `{"org": <its own org>, "packages": ["my-tool>=1", ...]}`: saves the user's packages, resolves `org lock + packages` constrained by the org's pins, builds it in the background and offers it (`pending`). `200 {"org", "lock_hash"}`; `[]` goes back to the org lock. 400 when the org gives no lock or the packages do not resolve |
| `POST /policy/ask-approval` | `{"org": <its own org>}`: on a computer without a managing org, the desktop asks the user to approve the package indexes this org's UI environment waits for (`ui_approvals`), in its own dialog. `200 {"approved", "lock_hash"}` once they answered (`lock_hash`: now being built); 409 without a desktop window; 400 when nothing waits. A client never approves an index itself, nor says which one is asked: it runs the org's packages |
| `POST /clients/restart` | `{"org": <its own org>}`: `202 {"restarting": true}`, then (after 0.2 s, in the agent) accept `pending` if any, stop this client, start it again with the same options. The desktop view reloads by itself; in `--web` mode the client should tell the user to reopen it (`tgzr --web`) |

## 7. Agent API for the desktop (user secret)

| Endpoint | |
|---|---|
| `GET /clients` | `{"clients": [{org, name, state, port, pid, origin, lock_hash, fell_back, message, badge, shown, memory_mb, last_used_at}]}`; state: `stopped|starting|running|crashed|failed`. Also `pending`, `ui_failed` (lock hash -> why), `ui_approvals` (lock hash -> the indexes, `name` and `url`, the user may approve), `ui_org_lock`, `ui_target`, and `ui_client` (the client this agent installs, `<distribution>==<version>`) |
| `GET /policy`, `POST /policy/managed-by`, `/approve`, `/revoke` | the home's publisher policy (V3-D26). A change forgets what the policy refused before, and tries those UI environments again |
| `POST /clients/{org}/start` | body `{window?: "none"|"browser", reload?: bool, dev_repo?: path, wait?: bool}` -> the client row + `launch_url`. For an org with no UI environment here yet: 401 `{"code": "not_signed_in"}` (sign in with `POST /signin`, then start again), 502 `{"code": "membership_required", "detail"}` (the user needs an invitation), 503 (unreachable) |
| `POST /clients/{org}/stop` | |
| `POST /clients/{org}/link` | a new `launch_url` |
| `POST /clients/{org}/shown` | `{"shown": bool}`: visibility (warm budget, V3-D35) |
| `GET/POST /clients/settings` | `{warm_clients, idle_minutes, warm_memory_mb}` |
| `GET /clients/events` | SSE: `clients` (the list, on change), `host` (`{id, org, op, args}`; section 5, and `approve_indexes` with `{indexes: [{name, url}]}`, which only the agent asks: answer true or false), `open` (`{link}`) |
| `POST /clients/host/{id}/reply` | `{"result": ...}` or `{"error": "..."}` |
| `POST /desktop/open` | `{"link": "tgzr://..."}`: hand a deep link to the running desktop (409 if none) |
| `POST /clients/overlay`, `POST /clients/restart` | as in 6, any org |
