---
name: tgzr-overview
description: The tgzr ecosystem's vocabulary, architecture and package map. Use when working on any tgzr code and you need to know what an org, module, event, projection, reaction, reactor, member, role, edge, home, client, app plugin, NiceApp, edge requirement or trusted publisher is, which tgzr package provides what, or how the org and the desktop fit together.
---

# The tgzr ecosystem

## Two sides

- **Org side** (server): one **org** per organization, `tgzr.orgs.org`. It is
  event sourced: every change is an **event** in an append-only log. Features
  come from **modules** installed by the org's operator.
- **Edge side** (desktop): each member has a **home** folder. The
  **launcher** installs and starts a **client** for each org, each in its own
  uv project ("client venv"). Started without arguments, it launches the
  client used last; `--manage` shows its page of connections. The client (`tgzr.edge.nice_client`) is a NiceGUI
  app, extended by **app plugins** (NiceApps).

The two sides talk over HTTP and WebSocket only: the generated SDK
`tgzr.orgs.client`, and `tgzr.orgs.connect` for sign-in (OIDC with PKCE),
token storage and event subscriptions.

## Org vocabulary

| Term | Meaning |
|---|---|
| module | A Python package that declares aggregates, commands, queries, projections, reactions and pages under one **namespace** (`tasks`). `org`, `edge_requirements` and `user_documents` are reserved for the built-in modules. |
| aggregate | An event-sourced object type (`tasks.Task`). Its events are its only state. |
| event | A fact (`tasks.Task.Created`). Events are **public API**: change them additively, or version them with upcasters. |
| command | A write on one aggregate (`POST /aggregates/tasks.Task/commands/create`), checked against one permission before the handler runs. |
| query | A read from the module's own projections (`/queries/tasks/board`). |
| projection | Tables (`tasks_*`) built from events, which can be rebuilt from the log at any time. A module reads other modules only through their events, into its own projections. |
| reaction | Module code run once per matching event (exactly once), dispatching the module's own commands. |
| page | A UI document (remote_ui JSON, no code) a module serves to clients. |
| reactor | An external process with an org API token: it subscribes to events and calls commands like any client (at-least-once delivery). |
| member | A person with an org membership and org **roles**. Roles grant **permissions** (`tasks:write`, `tasks:*`, `*`). |
| API token | An org-issued token with roles, for reactors and integrations. Shown once, revocable. |
| actor | Who caused an event: `<issuer>\|<subject>` for people, `org\|token:<id>` for tokens. |
| personal data | Event fields declared `PERSONAL_FIELDS`: encrypted and erasable per person. |
| publisher | Who ships a module. An org installs modules only from **trusted publishers**, each tied to one package index. `platform` is the tgzr publisher. |

## Edge vocabulary

| Term | Meaning |
|---|---|
| home | The member's tgzr folder (`--home-dir` > `TGZR_HOME` > `~/tgzr_home`). Only `tgzr.edge.home_manager` reads or writes its internal files. `orgs/<org>/{etc,apps,bin}` belong to plugins. |
| launcher | `tgzr.edge.launcher`, one executable: creates the home, installs and updates clients, starts them. By default it launches the (org, client) used last and shows only the progress; `--manage` shows its page; `--headless` shows nothing. |
| connection | One (org, client) of the home: an org's record and a client chain for it. Managed on the launcher's page, or inside a client by the Orgs Connections app (`tgzr.edge.nice_apps.orgs_connections`), when the org requires that plugin. |
| client | One org's desktop UI process (`tgzr.edge.nice_client`). One per org; it does not know about other clients. |
| app plugin / NiceApp | A package with an entry point in `tgzr.edge.nice_client.plugins`, giving a `NiceApp` with pages, header items, a menu and widgets. |
| edge requirements | What a module asks the members' clients to install (`Module(edge_requirements=fn)`). This is how an org deploys NiceApps. |
| user document | A named JSON document an app keeps for its user (`app.document(name, Model)`): its settings, a layout, the client's theme. A file in the app's folder of the home (`orgs/<org>/apps/<app>/documents/<name>.json`), synced with the org's built-in `user_documents` module, where it is identified by (member, app, name) and has a revision. Local first: when both sides changed, the org wins. |

## Packages

| Package | Role |
|---|---|
| `tgzr.orgs.org` | the org server, CLI, admin UI, and the module API (`tgzr.orgs.org.modules`) |
| `tgzr.orgs.modules.directory`, `tgzr.orgs.modules.tasks` | first-party modules, and reference code |
| `tgzr.orgs.client` | the HTTP SDK, generated from the org's OpenAPI |
| `tgzr.orgs.connect` | sign-in, token storage, `OrgConnection.subscribe()` |
| `tgzr.orgs.reactors.sdk` | helpers for reactors (the dependency of a reactor project) |
| `tgzr.orgs.reactors.example` | the reference reactor, to copy |
| `tgzr.edge.launcher`, `tgzr.edge.home_manager` | desktop install and home management |
| `tgzr.edge.nice_client` | the desktop client, and the app API (`tgzr.edge.nice_client.apps`, `.plugins`) |
| `tgzr.edge.nice_apps.example` | the reference NiceApp, to copy |
| `tgzr.edge.nice_apps.example_motd`, `..._motd_emoji`, `..._motd_widget` | services between NiceApps (D65): the MOTD service (contract + default implementation), an implementation replacing it, and a widget using it |
| `tgzr.edge.nice_apps.orgs_connections` | the Orgs Connections NiceApp: the home's connections, and opening other orgs, from inside a client |
| `tgzr.edge.nice_apps.hub` | the Hub NiceApp (D70): an app store over the org's package indexes; install, update and remove apps through the client's `PackageInstaller` service; store pages from each package's `tgzr_hub_data.toml` |
| `tgzr.edge.nice_apps.home_screen` | the Home Screen NiceApp: the client's launcher when installed; a dock and screens of any app's widgets, laid out by the user (user document `home_screens`) |
| `tgzr.libs.nice` | NiceGUI elements and tools: pydantic forms, remote_ui, themes, sortable |
| `tgzr.libs.package_management` | uv driven from Python, index reading, the hub's `Catalog` (D70), `PluginManager` |
| `tgzr.tools.devops` | developer tools: these skills (`tgzr.tools.devops skills sync`) |

The source of each package is at `https://github.com/tgzr-org/<package name>`.
The packages are published on the tgzr index `https://pi.alpha.tgzr.net/tgzr/beta`.

## Conventions across the code

- Configuration: every CLI resolves options as flag > environment variable >
  `.env` > default, with `pydantic-settings`.
- Errors are explicit: refuse with a clear reason rather than fall back silently.
- APIs are typed: explicit methods and pydantic models, no `__getattr__` magic.
- Features come from small packages discovered through entry points, not
  from one central application.
