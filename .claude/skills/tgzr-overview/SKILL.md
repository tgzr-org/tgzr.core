---
name: tgzr-overview
description: The tgzr ecosystem's vocabulary, architecture and package map. Use when working on any tgzr code and you need to know what an org, module, contract, event, event store, projection, follower, reaction, dead letter, reactor, service, member, role, edge, home, client, app plugin, NiceApp, edge requirement or trusted publisher is, which tgzr package provides what, or how the org and the desktop fit together.
---

# The tgzr ecosystem

## Two sides

- **Org side** (server): one **org** per organization, `tgzr.orgs.org`. It is
  event sourced: every change is an **event** in the append-only **event
  store** (`tgzr.orgs.eventstore`). Features come from **modules** installed
  by the org's operator.
- **Edge side** (desktop): each member has a **home** folder. The **TGZR
  desktop** (`tgzr`, with a Qt or a Rust window) is one window with an **org rail**;
  the local **agent** (`tgzr.edge.agent`) holds the token broker and the
  environment store, and starts one **client** per org in that org's UI
  environment (a lock-hash environment, V3-D22). The client
  (`tgzr.edge.nice_client`) is a NiceGUI app, extended by **app plugins**
  (NiceApps) written against **client API 4**: the current entity context,
  the Host service, the agent, `OrgSession`.

The two sides talk over HTTP only: command and query envelopes
(`POST /commands`, `POST /queries`), errors as problem documents, and an SSE
stream of events (`GET /events/stream`). `tgzr.orgs.connect` provides the
generic `OrgSession` and sign-in (OIDC with PKCE for people, client
credentials for services); typed calls come from each module's contract.

## Org vocabulary

| Term | Meaning |
|---|---|
| module | A Python package that declares aggregates, commands, queries, projections, reactions and pages under one **namespace** (`tasks`): a **contract** (`contract.py`: event models, `CommandRef` / `QueryRef` handles, importable without the org) and a server side (`server.py`, the `[org]` extra). `org`, `entities`, `access`, `edge_requirements` and `user_documents` are reserved for the built-in modules. |
| aggregate | An event-sourced object type (`entities.Entity`, `tasks.Assignment`). Its events are its only state. |
| event | A fact (`entities.Entity.Created`), a pydantic model (`DomainEvent`) with a committed JSON Schema per version. Events are **public API**: change them additively, or version them with upcasters. |
| event store | The append-only log of events, with positions, idempotency keys and per-person encryption (`tgzr.orgs.eventstore`). |
| contract | A module's client-facing half (`contract.py`): event models, payload/params/result models, and `CommandRef` / `QueryRef` handles. Clients depend on the module's base package (without `[org]`) and call it typed. |
| command | A write on one aggregate (`entities.Entity.create`, sent as an envelope to `POST /commands`), checked against one permission on one object (`on=`, default `org:self`) before the handler runs. An optional `Idempotency-Key` makes a retry return the original result. |
| query | A read from the module's own projections (`tasks.board`, via `POST /queries` or `GET /queries/tasks/board`). |
| projection | Tables (`tasks_*`) built from events, which can be rebuilt from the log at any time. A module reads other modules only through their events, into its own projections. |
| follower | What reads the log in order and keeps a position: projections and reactions. A failing projection halts; admins manage followers with `tgzr.orgs.org followers`. |
| reaction | Module code run once per matching event (exactly once), dispatching the module's own commands. |
| dead letter | An event a reaction (or reactor) failed on after its retries, parked for an admin to retry or resolve once the cause is fixed. |
| page | A UI document (remote_ui JSON, no code) a module serves to clients. |
| reactor | An external process authenticated as a service of the org (a credential issued by the org): it follows events over SSE and calls commands like any client, with automatic idempotency keys (at-least-once delivery, applied once). |
| member | A person with an org membership (`org:self#member`, every active member with the default seed). What they may do comes from **relations**: on entities (inherited down the tree), on groups (`group:<id>#member`), and on `org:self` (`admin`, and relations modules declare, such as `storage:manager`). There are no roles (V3-D84). |
| entity | A node of the org's typed tree (`project`, `episode`, `shot`, `task`…), from the built-in `entities` module. Types are data; modules extend a type with their own aggregate (`tasks.Assignment` on `task`, `extends=`). See `tgzr-entities-access`. |
| relation | Access granted by a tuple `object#relation@subject` (`entity:<id>#viewer@user:<iss>\|<sub>`), inherited down the entity tree. A module's `permissions=` binds each permission to the relations granting it; the closure index answers checks in one query. See `tgzr-entities-access`. |
| service | A **service principal** (reactor, integration) registered with `tgzr.orgs.org services create`, holding relations like a member (`org:self#reactor@service:<client id>`). The org issues its credential (V3-D55: a client id and a secret shown once, exchanged at `POST /services/token` for short org-signed tokens); no identity provider client is needed. There are no org API tokens. |
| actor | Who caused an event: `<issuer>\|<subject>` for people, `<issuer>\|<client subject>` for services. |
| personal data | Event fields declared `PERSONAL_FIELDS`: encrypted and erasable per person. |
| link | A connection between two orgs on the same OIDC issuer (built-in module `links`): the requesting org acts **as an org** in the target, which grants it relations (`org:link:<id>`) and service connections. People are never linked: they are invited, or join through open membership (V3-D38). Either side unlinks at once. |
| open membership | An org setting (`org.Membership`): any person of the org's issuer may sign in without an invitation and becomes a member, in the policy's groups. For service and community orgs (V3-D38). |
| publisher policy | `org.PublisherPolicy`: the publishers (index URLs) the desktops an org manages accept when building any environment, including partner orgs' (V3-D26). Linking never implies publisher trust. |
| publisher | Who ships a module. An org installs modules only from **trusted publishers**, each tied to one package index. `platform` is the tgzr publisher. |

## Edge vocabulary

| Term | Meaning |
|---|---|
| home | The member's tgzr folder (`--home-dir` > `TGZR_HOME` > `~/tgzr_home`). Only `tgzr.edge.home_manager` reads or writes its internal files. `orgs/<org>/{etc,apps,bin}` belong to plugins, `orgs/<org>/people/<person>/apps` to one person's. |
| desktop | `tgzr`: `tgzr.edge.desktop_qt` (Qt WebEngine) or `tgzr.edge.desktop_rust` (the system's web engine), one executable each, the same home (`tgzr.edge.desktop_common`). One window, an org rail (one icon per org, attention badges), the Manage view; `--single`, `--headless`, `--web`, `--dev-repo`. Replaces V2's launcher. |
| agent | `tgzr.edge.agent`: the local API, token broker (one refresh per org), environment store by lock hash, run in an entity's context, the org client manager (warm clients, badges). |
| org (connection) | One org of the home. Listed on the rail; inside a client without a rail (`--single`, `--web`) by the Orgs Connections app (`tgzr.edge.nice_apps.orgs_connections`), on the agent's API. |
| client | One org's UI process (`tgzr.edge.nice_client`), started by the agent in the org's UI environment and shown in the desktop. One per org; it does not know about other clients. |
| context | The entity the user picked in the client's header (`app.context.entity`, `@app.on_context_change`), kept in the `manage/context` user document. |
| Host service | What a NiceApp asks of its window (`tgzr.edge.nice_client.host.Host`): notify, rail badge, open links, file pickers, reveal; `desktop`, `browser` or `headless`. |
| app plugin / NiceApp | A package with an entry point in `tgzr.edge.nice_client.plugins`, giving a `NiceApp` (`client_api=">=4,<5"`) with pages, header items, a menu, widgets and context handlers. |
| edge requirements | What a module asks the members' clients to install (`Module(edge_requirements=fn)`). This is how an org deploys NiceApps. |
| user document | A named JSON document an app keeps for its user (`app.document(name, Model)`): its settings, a layout, the client's theme. A file in the person's folder of the home (`orgs/<org>/people/<person>/apps/<app>/documents/<name>.json`), synced with the org's built-in `user_documents` module (with live push over SSE), where it is identified by (member, app, name) and has a revision. Local first: when both sides changed, the org wins. |

## Packages

| Package | Role |
|---|---|
| `tgzr.orgs.org` | the org server, CLI, admin UI, and the module API (`tgzr.orgs.org.modules`) |
| `tgzr.orgs.modules.directory`, `tgzr.orgs.modules.tasks` | first-party modules (contract-first: `contract.py` + `server.py`), and reference code |
| `tgzr.orgs.modules.status` | entity statuses typed by schemes (V3-D75): the `status.schemes` extension point (`basic`, `production`), the `status.scheme` key (entity type -> scheme, cascading), the org refusing statuses outside the scheme, `status.choices` for GUIs |
| `tgzr.orgs.modules.points`, `.boosts` | what a points org runs (V3-D89): a wallet per person and signed receipts (`points.kinds` and `points.rules` extension points); boosts, trust and how they are earned |
| `tgzr.orgs.modules.points_client` | which linked org keeps this org's points (`points_client.points_org`), and `check_receipt` for modules paid in points |
| `tgzr.orgs.modules.wishes` | the org's wishlists: wishes as entities with their own status scheme, moderated, upvoted with trust |
| `tgzr.orgs.contract` | the light contract (pydantic only): `DomainEvent`, `CommandRef` / `QueryRef`, envelopes, problem documents; what module contracts import |
| `tgzr.orgs.eventstore` | the event store and aggregates under the org |
| `tgzr.orgs.connect` | sign-in (PKCE for people, `ClientCredentials` for services), token storage, `OrgSession` (commands, queries, pages, events, SSE stream), a script's context (`script.current`) |
| `tgzr.orgs.reactors.sdk` | helpers for reactors (the dependency of a reactor project) |
| `tgzr.orgs.reactors.example` | the reference reactor, to copy |
| `tgzr.edge.desktop_qt`, `tgzr.edge.desktop_rust`, `tgzr.edge.desktop_common`, `tgzr.edge.agent`, `tgzr.edge.home_manager` | the desktop window, the local agent, home management |
| `tgzr.edge.nice_client` | the org client, and the app API, client API 4 (`tgzr.edge.nice_client.apps`, `.plugins`, `.context`, `.host`, `.agent`) |
| `tgzr.edge.nice_apps.example` | the reference NiceApp, to copy |
| `tgzr.edge.nice_apps.example_motd`, `..._motd_emoji`, `..._motd_widget` | services between NiceApps (D65): the MOTD service (contract + default implementation), an implementation replacing it, and a widget using it |
| `tgzr.edge.nice_apps.orgs_connections` | the Orgs Connections NiceApp: the home's orgs, opening, signing in to and adding them through the agent, for clients without a rail |
| `tgzr.edge.nice_apps.hub` | the Hub NiceApp (D70): an app store over the org's package indexes; install, update and remove apps through the client's `PackageInstaller` service (overlay locks built by the agent); store pages from each package's `tgzr_hub_data.toml` |
| `tgzr.edge.nice_apps.home_screen` | the Home Screen NiceApp: the client's launcher when installed; a dock and screens of any app's widgets (a Context widget among them), laid out by the user (user document `home_screens`) |
| `tgzr.edge.nice_apps.apps_drawer` | the App Drawer NiceApp: a right drawer tab listing every app and widget, with a search and the user's favorites (user document `favorites`); an App Drawer widget |
| `tgzr.edge.nice_apps.points` | Boost & Trust: the user's points, gifts, the daily boosts, and the `PointsService` other apps charge points with |
| `tgzr.edge.nice_apps.wishes` | the Wishes NiceApp: list, moderation, upvotes; its toolbar context `wishes.wish` |
| `tgzr.edge.nice_apps.entity_browser` | the Entity Browser NiceApp (optional, from the hub): the org's entities in columns (`entities.children`, `search`, `path`), the selected one's details, Make current; display options in user document `settings` |
| `tgzr.edge.nice_apps.native_apps`, `tgzr.libs.native_apps`, `tgzr.orgs.modules.native_apps` | Native Apps (V3-D61): native apps such as Blender run in an entity's context through installable plugins (`tgzr.native_apps` entry points), configured by the `native_apps.settings` key; the `tgzr-native-apps` skill |
| `tgzr.edge.native_apps.blender` | the Blender native app plugin, its Open in Blender action and its startup script |
| `tgzr.edge.native_apps.blender_example` | an example of tools inside Blender: a startup hook adding a Hello TGZR menu and side panel tab, to copy |
| `tgzr.edge.nice_apps.processes` | the Processes NiceApp: the runs the agent started for the org, their output, Kill |
| `tgzr.edge.nice_apps.settings_editor` | the Settings NiceApp (V3-D74): a tab per settings key, the entity tree marking where the open key is set, the key at a level as a Form (each field's origin and cascade), a Cascade (fields against levels) or a Compare (the children); staged edits saved with a message; forms from the keys' JSON Schemas and hints |
| `tgzr.libs.nice` | NiceGUI elements and tools: pydantic forms, remote_ui, themes, sortable, schematic view |
| `tgzr.libs.package_management` | uv driven from Python, index reading, the hub's `Catalog` (D70) |
| `tgzr.libs.plugins` | `PluginManager`: plugins discovered through entry points; `packaging` only, runs inside native apps (V3-D50) |
| `tgzr.libs.services` | typed services for NiceApps, native apps and scripts, service packages (`tgzr.edge.services`); no dependencies (V3-D48) |
| `tgzr.tools.devops` | developer tools: these skills (`tgzr.tools.devops skills sync`) |

The source of each package is at `https://github.com/tgzr-org/<package name>`.
The packages are published on the tgzr index `https://pi.public.tgzr.net/tgzr/beta`.

## Conventions across the code

- Configuration: every CLI resolves options as flag > environment variable >
  `.env` > default, with `pydantic-settings`.
- Errors are explicit: refuse with a clear reason rather than fall back silently.
- APIs are typed: explicit methods and pydantic models, no `__getattr__` magic.
- Features come from small packages discovered through entry points, not
  from one central application.
