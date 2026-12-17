# WORKLOG: tgzr.core V3 build

Working status for whoever continues (human or agent). The binding plan is
`tgzr.pm.claude/V3/milestones.md`; handoff notes go to `tgzr.pm.claude`
(branch `implem-1`).

## Ground rules for this build (set by the project owner, 2026-11-22)

- This repository: one commit (or a few) per milestone on `main`. **Commit only after the project
  owner confirms**, and push to `origin` (`tgzr-org/tgzr.core`) only when the owner says so. Everything
  up to the last session's end is pushed.
- Handoffs: `tgzr.pm.claude`, branch `implem-1`, committed and pushed to `origin/implem-1`.
- At most two helper agents at a time besides the main one.
- Allowed local installs: `pgserver` (PostgreSQL for the postgres tests), Blender 5.3 portable, rustup.
- Strict milestone order; quality over speed.
- V2 sources (read-only): `E:\DEV_CLAUDE\_TGZR_ORG_\packages` (the first machine); this machine is
  Linux (`/home/dee/DEV/_TGZR_`), with local orgs in `../ORGS/DevOrgV3` (port 8080) and `DevOrgV31` (8081).
- Releases: by hand (see "Releases"), versions `0.3xx` (V3-D39).

## TODO

- (owner, 2026-12-09) Ensure a user cannot create an entity unless they can at least read all
  its siblings. Probably already true through relations: creating needs `entities:write`
  (editor) on the parent, and editor implies viewer, inherited by the children. Gaps to check:
  an org-wide role granting `entities:write` without viewer on the parent's children, and
  **move** (and rename), which checks `entities:write` on the entity only, not on the new
  parent.
- (owner, 2026-12-11) A proper org call for a member's name from an event actor
  (`<issuer>|<subject>`). The entity collections' levels query resolves `changed_by_name` by
  splitting the actor at its first `|` and building a throwaway `Principal` for
  `ModuleContext.member_id` (`_actor_names` in its server.py); a `ModuleContext` method taking
  the actor (or identity) is the module API change to make, then use it there.
- (owner, 2026-12-11) Back without redrawing a page that keeps its state in the address
  (the Entity Browser's `?entity=`, later the Collections pages' `?at=` and filters). Today
  `push_address` (nice_client, client API 3.4) moves the address, and Back draws the page again
  because `entity` is a page argument. The idea: the page stops declaring `entity` as an
  argument (it reads `?entity=` from the address when it is built), a click calls
  `ui.navigate.to` (NiceGUI then only pushes the history entry, the page's arguments did not
  change), and one handler per client on the router's public `on_path_changed` does what a
  click does on Back/Forward (open the columns down to that entity; empty: the roots). The
  router has no way to remove a handler, hence one per client sent to the page shown. The
  owner is not sure it is not too hacky: decide before doing it.
- (owner, 2026-12-11) V3-D67, decided, to build later: archiving an entity archives its
  subtree (one `Archived` event; the `entities.tree` projection treats the descendants as
  archived, so `children`, views, the tasks board and collection members hide them), and
  `entities.search` excludes archived entities by default (`include_archived` to see them).
  Open points are listed in V3-D67 (restoring under an archived ancestor, indexes).
- (owner, 2026-12-14) After an org module upgrade, the desktop sometimes needs two restarts
  ("update available" stays after the first). Cause: the client's own check
  (`UiEnvironment.check`, nice_client `ui_env.py`) sees the org's new UI lock but never tells
  the agent. On Restart, the agent's `ClientManager.restart` (edge.agent `clients.py`) has no
  pending environment to accept; `start` → `refresh_ui_lock` only then learns the new lock,
  `prefetch_in_background`s it without waiting, and starts the old `current`. The chip comes
  back (`agent_target != running`), and the second restart accepts the built pending env. One
  restart is enough only when the agent had already refreshed and prefetched (a client start
  after the upgrade). Plan:
  1. Agent `restart()` refreshes the UI lock first; if the target is not current, builds it in
     the foreground (or waits for an in-flight prefetch of the same hash, no second build),
     makes it current, then starts. A failed build is recorded as today and the current env
     starts, with the reason shown.
  2. (Follow-up, if restarts feel slow) the client's check asks the agent to refresh and
     prefetch in the background (new endpoint, e.g. `POST /clients/refresh`; 404 from an old
     agent: nothing more shown), so Restart is usually instant. Protocol change:
     `CLIENT_PROTOCOL.md`.
  3. The chip says "update available" / "preparing update" / "restart to update".
  4. Agent tests: new org lock with nothing prefetched → one restart runs it; restart during a
     prefetch of the same lock waits for it; failed build → current env + failure reported;
     (with 2) a client check triggers the prefetch.
  5. Fix the `ui_env.py` docstring ("The agent prefetches it" is not true today).
  The fix is in the agent: desktops get it with the TGZR executables.
- (owner, 2026-12-14) The Entity Browser's entity tile (the "entity" widget, Add to Home
  Screen; `EntityTile` in entity_browser `app.py`) gets an `icon` option next to `color`
  (empty: `view_column`, as today). tgzr.libs.nice's pydantic_ui has a `ColorField` but no
  icon picker: a plain text field (a Material icon name), or an `IconField` there first.

## Status

| Milestone | Status |
|---|---|
| M0 Repository, CI, release | done (see handoff-2026-11-23-M0) |
| M1 Event store and log follower | done (commit 45a1014, handoff-2026-11-23-M1) |
| M2 API, identity, contracts | done (commit e5f8eeb, handoff-2026-11-23-M2) |
| M3 Entities and access | done (handoff-2026-11-23-M3) |
| M4 Requirements, environments, agent | done (handoff-2026-11-23-M4) |
| M5 Desktop and client API 3 | done (handoff-2026-11-23-M5); manual desktop check in progress (owner); executables built by CI |
| M6 Blender | done (handoff-2026-11-23-M6); desktop clicking check and a `tgzr.tools.devops ci blender` run open |
| M7 Cross-org primitives | done (commit c2ecacd, handoff-2026-11-23-M7); reduced by V3-D38 (handoff-2026-11-23-M7b) |
| PostgreSQL (all milestones) | done 2026-11-24: 306 passed, 1 skipped by design (handoff-2026-11-24) |
| Between M7 and M8: `tgzr.libs.plugins`, one `EntityRef` (V3-D50, V3-D51) | built 2026-11-28, not released |
| M8 Headless and farm | mostly built (handoff-2026-11-28-M8): V3-D48, V3-D52, V3-D53, jobs, job tokens, Deadline, reactor declarations/heartbeats/exports; open: the reactor supervisors, the end-to-end farm check with one trace |
| After M8: settings (V3-D49) | core and admin UI editor built 2026-11-28; the client Manage view editor left |
| ANDARTECH sub-folders + AppUI (V3-D69, V3-D70) | built 2026-12-12, released in 0.336.2 (handoff-2026-12-12-subfolders-appui); reply to ANDARTECH: `../andartech-reply-filespec-subpaths.md` |
| Storage local folder marker (V3-D71) | built 2026-12-12, released in 0.337 (handoff-2026-12-12-local-folder-marker); also fixes the `tgzr-naming` and `tgzr-native-apps` skill frontmatters broken in 0.336.2 |
| Entity path search (V3-D72) and Manage > Overview Home section | built 2026-12-13, released in 0.337: no `/` in entity codes and names, `text` with `/` is a path, pickers up to 50 suggestions with each ancestor read once; Overview shows the home, dev repo and versions (agent `/health` gives `versions` and `python`, `TGZR_DEV_REPO` to clients); the entity tile shows its live path (no label) or the user's label whole; Processes shows a run's result collapsible, as a read-only JSON editor (`ui.json_editor` follows dark mode, `tgzr.libs.nice` theme CSS) |
| Entity actions on every entity path (V3-D73, client API 3.5) | built 2026-12-13, released in 0.337; from ANDARTECH's request: `manage.entity_path`, a right click on each code, an arrow after the last |

## M1 progress (2026-11-23)

- Done: `tgzr.orgs.contract` (events part), `tgzr.orgs.eventstore` (store, aggregates,
  follower scheduler, crypto, schemas), `tgzr.libs.telemetry`; org, connect and the
  directory/tasks/community modules imported; org ported onto the new store
  (projections/reactions as followers, fresh core migration, `/health` with followers and
  dead letters, `followers` and `schemas` CLI groups, admin Followers page); event
  schemas exported for builtins, directory, tasks.
- Decisions taken during the port: test-only `org_testing.command_context` +
  `TestStore.save` keep V2 low-level tests readable; `test_sdk.py` (generated SDK, V3-D10)
  and `test_pg_ordering.py` (library internals) dropped, their subjects covered by
  `test_org_connect.py` and the event store suite; `tgzr.orgs.connect[client]` extra removed.
- pyright excludes `tgzr.orgs.org` and `tgzr.orgs.connect` (V2 type debt, typed in M2).
- PostgreSQL tests use `pgserver` locally (root dev group).

## Decisions (M3)

- Transitional roles (see handoff M3): role permissions apply org-wide; relations decide
  otherwise; role R = group:R. `ACCESS_SEED` and roles-as-group-aggregates left open.
- Owner instruction 2026-11-23: PostgreSQL tests are skipped (`-m "not postgres"`) until the
  end of the build, then run once over everything.

## Releases

Built by hand with `tools/release.py build --version <v> --out <dir>` (siblings pinned `==<v>`)
and uploaded with twine to `https://pi.alpha.tgzr.net/tgzr/beta/` (owner decision 2026-11-24: no
GitHub CI release). Versions follow the index's convention: V1 0.1xx, V2 0.2xx, V3 0.3xx.

| Version | Date | Commit | What |
|---|---|---|---|
| 0.300 | 2026-11-24 | 6d0b707 (tag `v0.300`) | First V3 upload: the 28 tgzr.core wheels (no sdists), M0 to M7b. A fresh install of `tgzr.orgs.org[admin-ui]==0.300` and `tgzr.edge.desktop==0.300` resolves every tgzr package to 0.300. |
| 0.301 | 2026-11-24 | 10a2ebb (tag `v0.301`) | The org always gives its UI lock (0.300 orgs with no home plugin gave none, so the `tgzr` executable could not start their client); the agent builds the client alone from the org's indexes; the desktop's Restart button. Fresh installs from the beta index alone resolve every tgzr package to 0.301; the org image starts a fresh org. |
| 0.302 | 2026-11-24 | 8fc58e5 (tag `v0.302`) | The org stops at once (event streams end on stop, a 5 s graceful-shutdown limit, no supervisor traceback); Manage > Publishers tab; `tgzr approve` forwarded, new `tgzr managed-by`. A fresh install from the beta index alone resolves every tgzr package to 0.302. The GitHub release builds the executables and the image. |
| 0.303 | 2026-11-24 | cd7b794 (tag `v0.303`) | The community module's NiceApps at the client's exact version; `0.0.0.dev0` fallback version; PostgreSQL listener on a Unix socket, UTC timestamps. A fresh install from the beta index alone resolves every tgzr package to 0.303. The GitHub release builds the executables and the image. |
| 0.304 | 2026-11-24 | 3cbd8d4 (tag `v0.304`) | Hub images served (the client's catch-all page stays the last route; the hub's image cache on one route); Discover lists the org's apps right after sign-in (`PackageInstaller.load_indexes()`) and says why when there are none. A fresh install from the beta index alone resolves every tgzr package to 0.304. Released without rerunning the full suite (owner's call); the client and hub suites passed. |
| 0.305 | 2026-11-24 | 7970e65 (tag `v0.305`) | Hub installs work: the agent resolved the user's packages (the overlay on the org's UI lock) with no package index; it now uses the org's indexes, else `TGZR_INDEX_URL`. Checked by hand with a `--dev-repo` desktop: the overlay environment with the example app was built; switching to it on restart is to be checked with the 0.305 executable. A fresh install from the beta index alone resolves every tgzr package to 0.305. Released without rerunning the full suite (owner's call); the agent, installer and hub tests passed. |
| 0.306 | 2026-11-24 | 22762ab (tag `v0.306`) | Restart into the agent's pending UI environment (Updates page, hub banner): after an executable update a client had no way to its newer version; the desktop's Manage title shows the agent's version (`/health`). Clients up to 0.305 lack the button: delete `<home>/agent/ui/<org>.json` once. A fresh install from the beta index alone resolves every tgzr package to 0.306. Released without rerunning the full suite (owner's call); the edge suites passed but `test_check_report` (the owner's workspace without the example app) and the known timing-dependent `test_environments_through_the_agent_api`. |
| 0.307 | 2026-11-24 | 0961ab3 (tag `v0.307`) | The window's close button hides TGZR to the tray; the tray's Quit stops the desktop and the agent (new `POST /shutdown`) with every org client; the tray menu lists the orgs and Manage and shows or hides the org rail (hidden by default); the rail (120 px) and the tray show each org's name from its `/info`; `ensure_running` no longer times out when an agent is still stopping. A fresh install from the beta index alone resolves every tgzr package to 0.307. Released without rerunning the full suite (owner's call); the agent, desktop and nice_client suites passed. |
| 0.308 | 2026-11-25 | 10a67b0 (tag `v0.308`) | First-run splash: the executable embeds Python and installs only the new `tgzr.edge.bootstrap` launcher (29 wheels now), which installs the desktop with uv behind a Tk splash (the console for commands); `tgzr --help` lists `--home-dir` and every command, with option help texts. `tgzr self update` never reaches a newer version (pinned requirements), so it left the help. A fresh install from the beta index alone resolves every tgzr package to 0.308. Released without rerunning the full suite (owner's call); the agent, desktop, bootstrap and tools tests passed. |
| 0.309 | 2026-11-25 | 9a3014a (tag `v0.309`) | The first-run splash stays until the desktop's window is shown (its own process, closed from the new `tgzr.edge.desktop.startup` hook); uv compiles bytecode during the install; a second `tgzr` shows and raises the running desktop (empty link through `POST /desktop/open`, `AllowSetForegroundWindow` on Windows). A fresh install from the beta index alone resolves every tgzr package to 0.309. Released without rerunning the full suite (owner's call); the agent, desktop, bootstrap and tools tests passed. |
| 0.309.1 | 2026-11-25 | dc53e6d (tag `v0.309.1`) | Windows: the agent starts with a hidden console (`CREATE_NO_WINDOW`, not `DETACHED_PROCESS`), so org clients and uv open no console window (closing it killed the client). Effective once the agent restarts. A fresh install from the beta index alone resolves every tgzr package to 0.309.1. Released without rerunning the full suite (owner's call); the agent and home_manager tests passed. |
| 0.309.2 | 2026-11-25 | 54abd62 (tag `v0.309.2`) | Windows: the desktop starts the agent with `python.exe`, not `pythonw.exe` (a GUI program, which Windows gives no console even with `CREATE_NO_WINDOW`): 0.309.1 still opened a console per org client. A fresh install from the beta index alone resolves every tgzr package to 0.309.2. Released without rerunning the full suite (owner's call); the agent tests passed. |
| 0.310 | 2026-11-25 | 43b899a (tag `v0.310`) | Orgs Connections: one **Open** per card (in the desktop, `tgzr://<org>` through the Host service: the org in the desktop's window), the rest in a ⋮ menu (Open in new window, Open in browser, Sign in or Sign out from the new `signed_in` of `GET /clients`, Stop); deep links take `?window=new` (a pop-out); `tgzr --org <name>`; `tgzr --reload` with the window ("reload mode" in the titles and Manage); `--web` clients marked shown (no idle stop); the Orgs page redraws only on changes. A fresh install from the beta index alone resolves every tgzr package to 0.310. Released without rerunning the full suite (owner's call); the agent, desktop, orgs_connections, nice_client, home_manager and tools tests passed (258). CI's test jobs fail on runner setup (no libEGL on Linux, pgserver `initdb` on Windows, Windows UI timing and fonts) and Blender on "Locate Blender": next. |
| 0.311 | 2026-11-25 | 2f2ab1f (tag `v0.311`) | New optional app **Basic Entity Browser** (`tgzr.edge.nice_apps.basic_entity_browser`, from the hub, not in `NICE_APPS`): the readable entities in resizable columns, path, centered search, details pane (Use as context), opens on the current context, display options in user document `settings` (30 wheels now). `tgzr.libs.nice`: class `tgzr-drawer` (the drawers' look, next to `tgzr-chrome`). A fresh install from the beta index alone resolves every tgzr package to 0.311. Released without rerunning the full suite (owner's call); the browser (29), tgzr.libs.nice and tools tests passed. Layout (scroll kept right, no vertical scrollbar, pane against the right drawer) checked by hand (owner, 2026-12-01). |
| 0.320 | 2026-11-26 | a4e5d4d (tag `v0.320`) | Entity Browser renamed `tgzr.edge.nice_apps.entity_browser` (was `basic_entity_browser`; app `entity_browser`); its search under the selected entity, by type, by pages, results above the columns; `entities.search` takes `under` and `offset`. Admin UI: entity type icons, edit a type. V3-D40: `NiceApp.modules_available` / `missing_modules`, hub data `org_modules` and `[permissions]` shown by the hub (`access.check`). Hub: editable installs, `--dev-repo` warnings. Client: header items wrap, resizable drawers (`tgzr.libs.nice` `resize_handle`). Desktop: rail Hide and Quit; `tgzr` says when it waits for the previous agent. Numbered 0.320 by the owner (still the V3 0.3xx series). Released without rerunning the full suite (owner's call); the affected packages' fast tests passed; a fresh install from the beta index alone resolves all 30 packages to 0.320. Checked by hand (owner, 2026-12-01). |
| 0.321 | 2026-11-26 | 49420d0 (tag `v0.321`) | Themes from packages (V3-D41): entry point group `tgzr.libs.nice.themes` (`installed_themes`, `available_themes`, `load_theme`), read-only next to the built-ins, `Branding.default_theme`, lenient loading of the saved theme config (a removed theme falls back to the default, a clashing user theme becomes "<name> (mine)"), theme packages are "Look and feel" in the hub; the example branding ships "My Studio" as its default. Hub: Settings → Clear cache (`Catalog.clear()`). Released without rerunning the full suite (owner's call); the affected packages' fast tests passed (439); a fresh install from the beta index alone resolves all 30 packages to 0.321. Checked by hand (owner, 2026-12-01). |
| 0.322 | 2026-11-27 | 0544696 (tag `v0.322`) | Agent: UI locks installed with the resolver's index order (`resolve.index_args`: first index `--default-index`, searched last); failed background builds and publisher-policy refusals are logged, recorded with their cause (`UiChain.build_errors`, `ui_failed`), shown on the Updates page (no false "update available") and retried after 15 minutes. Found on andarta (its package also on tgzr/beta, then the home managed by miyu refusing andartech/beta). Released without rerunning the full suite (owner's call); the affected fast tests (319) and the agent's slow tests passed; a fresh install from the beta index alone resolves all 30 packages to 0.322. |
| 0.323 | 2026-11-27 | f0897e1 (tag `v0.323`) | Updates with the user's own packages compare the org's lock with the one the agent derived the environment from (`ui_org_lock`, `ui_target`), no false "update available" (miyu); Manage → Packages shows Restart once the new environment is built; the hub browses by publisher and by source index. Released without rerunning the full suite (owner's call); the affected fast tests (308) passed; a fresh install from the beta index alone resolves all 30 packages to 0.323. |
| 0.324 | 2026-11-27 | 1ef03d6 (tag `v0.324`) | The hub advertises org modules and reactors (V3-D42): listed with the apps (only with hub data), never installed; every card shows its kind; a type filter kept from page to page; a module's page shows whether the org has it and the requirement (`[org]`), a reactor's the `uvx` command; reactors declare `tgzr.orgs.reactors`; Tasks, Directory, Community, DCC sessions and the example reactor ship hub data, required by `tools/tests`. Released without rerunning the full suite (owner's call); the affected fast tests passed; a fresh install from the beta index alone resolves all 30 packages to 0.324. Clear the hub's cache once. |
| 0.325 | 2026-11-27 | 8ecc0c6 (tag `v0.325`) | Hub: an app's services (V3-D43: hub data `[services]` from `hub-data sync`, checked; Services section linked both ways); catalog `READER_VERSION` (an older hub's entry is read again); a branding tie uses the first by entry point name with a warning (V3-D44). Released without rerunning the tests (owner's call); the affected fast tests (430) passed before; a fresh install from the beta index alone resolves all 30 packages to 0.325. |
| 0.326 | 2026-11-27 | 81570b7 (tag `v0.326`) | Messages (V3-D45): org module `tgzr.orgs.modules.messages` (a delivery per recipient, read receipts, the recipient's categories and archive, remote UI bodies with `messages:send_ui`) and app `tgzr.edge.nice_apps.messages` (Inbox, Outbox, Settings, unread widget, per-category counts in the header, mini inbox, `MessageService`), deployed by the module. Platform: `@app.on_org_events`, `DocumentPush.connected`, `org.lookup` (names, a group's members, `ids`), `MentionInput`/`MentionPicker`, `org_suggest`/`org_resolve`, `ModuleContext` people API, remote UI `confirm_actions`. Released without rerunning the tests (owner's call); the full non-slow suite ran before the last changes (1647 passed; the 3 orgs_connections failures predate it, the 2 idle CPU checks pass alone), the affected suites after them; a fresh install from the beta index alone resolves all 32 packages to 0.326. Checked by hand (owner, 2026-12-01). |
| 0.327 | 2026-11-27 | 6fa2746 (tag `v0.327`) | Discover TGZR: optional app `tgzr.edge.nice_apps.discover` (story decks: the intro, then artists, production managers, devs & TDs, IT, indie projects; deck engine with SVG symbols, steps, keys and click zones, presenting, notes; also standalone, `tgzr-discover`). Platform: `app.context.set_presenting`, desktop page fullscreen (rail hidden), desktop profile paths resolved (Chromium refused `..`: no caches), `tgzr_branding.logo_svg()`/`animate_logos()`. Released without rerunning the full suite (owner's call); the affected suites (discover, nice_client UI, desktop Qt, libs.nice) passed; slides checked in headless Chromium and Firefox; a fresh install from the beta index alone resolves all 33 packages to 0.327. The deck in the client, real desktop fullscreen, a presentation remote and light themes checked by hand (owner, 2026-12-01). |
| 0.328 | 2026-11-29 | 60211d3 (tag `v0.328`) | ANDARTECH's C1-C6 and most of M8: `tgzr.libs.services` (services for apps, DCC plugins and scripts), background runs with an entry point (`tgzr run --background --entry`, run folders), `WorkFiles`/`DccUI`, `tgzr.libs.plugins`, one `EntityRef`; `tgzr.orgs.modules.jobs` with org-signed job tokens and a watchdog, `tgzr.farm.deadline`, runs by lock hash; settings inherited down the entity tree (V3-D49, admin UI editor); reactor declarations, heartbeats, health and exports. Client API 3.1, DCC API 1.1. 37 wheels (4 new). Released without the full suite (owner's call): the gap since the last full run passed (client apps, desktop, client/DCC/agent: 417; slow package_management/home_manager/client: 18), after the per-step affected runs and real Blender 5.3; a fresh install from the beta index alone resolves all 37 packages to 0.328. Hand checks pending (handoff-2026-11-28-M8.md); reactor and watchdog hand checks wait for V3-D55 (no IdP client per service). |
| 0.329 | 2026-11-29 | eca32a7 (tag `v0.329`) | V3-D55 credentials issued by the org and hosts enrolled by a human login (org-side and host supervisors); V3-D56 pipelines as job choreography (`jobs.Job.record_output`/`OutputProduced`, `outputs` on completion, `caused_by`); V3-D57 farm DCC environments resolved at submit from the hosts' DCC probes (`tgzr reactors report-dccs`, `environments.context` with `farm`), a DCC's bundled packages resolved with placeholder wheels; the settings example pair (`entity_settings_example` module and app); fixes: an expired session asks to sign in again and the agent logs to `agent/logs/agent.log`, the client checks for UI updates by itself, `/info` client API 3.1, adding an `http://` org keeps its scheme, desktop Copy buttons, the Access page's subject picker. 39 wheels (2 new). Released without the full suite (owner's call): the affected suites passed (927 + desktop, client, examples, jobs); a fresh install from the beta index alone resolves all 39 packages to 0.329. Linux executable built locally and attached; org image pushed by hand (`ghcr.io/tgzr-org/tgzr-org:0.329`, `:latest`); the Windows executable is missing (Actions billing). Hand checks pending (owner's list of 2026-11-29). |
| 0.330 | 2026-11-30 | 506463a (tag `v0.330`) | Trusted publishers may list several indexes (main first); `modules install` pins a module to its publisher's main index when resolved through another (an index inheriting it), `modules pin` repairs installed modules (ANDARTECH's org refused its platform modules on 0.328); the admin UI Publishers page names the server's own setting. 39 wheels. Released without the full suite (owner's call): tgzr.orgs.org and package management passed (684 + 3 slow installer tests); a fresh install from the beta index alone resolves all 39 packages to 0.330. Linux executable built locally and attached; image pushed by hand (`:0.330`, `:latest`); no Windows executable (Actions billing). |
| 0.331 | 2026-11-30 | fd449be (tag `v0.331`) | Actions (V3-D58, client API 3.2): contexts declared by host apps, actions from apps and action packages, Manage's Actions page; the entity browser's Use as context and Open in Blender are actions. Hub: extensions (action and service packages, with hub data) listed and installed, `[actions]` and `[action_contexts]` hub data written by `hub-data sync` (V3-D59, catalog reader 3). Manage: Attention page. Entity browser: the context chip and `context_in_header` moved from Manage; the label is set on the Settings page. Themes: a new TGZR theme, brighter accents. Discover: the TGZR Tech Deep Dive story (nine chapters). Example app: New note in the right drawer. Desktop title names `--dev-repo`. 39 wheels. Released without the full suite (owner's call): the affected packages' tests passed; a fresh install from the beta index alone resolves all 39 packages to 0.331. Linux executable built locally and attached; image pushed by hand (`:0.331`, `:latest`); no Windows executable (Actions billing). Checked by hand (owner, 2026-12-01): actions in the details pane and the entity menu (right click), Manage's Actions and Attention pages; the hub's Extension filter waits for a published extension package. |
| 0.332 | 2026-12-01 | 45b91b4 (tag `v0.332`) | Launchers (V3-D60, ANDARTECH's item 11): `DccDescriptor` is `DccLauncher` (base `Launcher`), entry point group `tgzr.launchers` (no alias); new environment profile `launchers`: the agent builds it, runs `python -m tgzr.dcc.core.probe` there and reads only its catalog (installs, probes, launch recipes as data), cached per lock hash; no default and no fallback, so an org must add `tgzr.dcc.blender` to its `launchers` profile or no DCC opens. `tgzr launchers`, agent `POST /launchers`, org `POST /hosts/me/launchers` for `tgzr reactors report-dccs`; farm jobs choose from the node's latest catalog. The executable passes `tgzr launchers` to the agent. Migration guide: `tgzr.pm.claude/V3/andartech-0332-migration.md`. 39 wheels. Released without the full suite (owner's call): the affected suites passed (382), real-Blender tests not run; a fresh install from the beta index alone resolves all 39 packages to 0.332. GitHub Actions work again: Linux and Windows executables and the org image built by CI. |
| 0.333 | 2026-12-01 | 84a0ca8 (tag `v0.333`) | Discover: the TGZR Tech Overview story (one schema from the workstations to the cloud, zoomed chapter by chapter; hover or click a part for its connections) and a button back to the stories in the deck. Also used by the new tgzr.org site (`tgzr-org/tgzr.www.org`, tag `v0.333`), whose Docker build installs the newest Discover. 39 wheels. Released without rerunning the suite (owner's call): the Discover tests passed; a fresh install from the beta index alone resolves all 39 packages to 0.333. Executables and org image: GitHub Actions on the release. |
| 0.334 | 2026-12-08 | b1f17df (tag `v0.334`) | Native Apps (V3-D61, a prototype beside DCC sessions): org module `tgzr.orgs.modules.native_apps` (cascading settings), `tgzr.libs.native_apps` (plugins, this computer's configuration, uv environments, editable packages, entries), the Native Apps app (`NativeAppsService`, Open in <App>, Environments page), Blender for Native Apps (4.2, 4.5, 5.3; `startup.py`, startup hooks, entries) and its example, the Processes app; the agent's `/spawn`, terminate and output. `tgzr.orgs.contract`, `tgzr.orgs.connect`, `tgzr.libs.services` require Python >= 3.10 (`ci py310`). Hub data `deprecated` (catalog reader 4), set on DCC sessions; the DCC Open in Blender action removed. Entity browser: Show in Entity Browser, Make current (was Use as context). Messages: entity menus. Action menus: tooltips on icons. ANDARTECH's migration guide: `../andartech-native-apps-migration.md`. 45 wheels. Released without rerunning the suite (owner's call): the affected packages' tests passed (real Blender 5.3 included), `release.py check`, workspace, lint, types, skills, contracts, schemas, docs; a fresh install from the beta index alone resolves all 45 packages to 0.334. Executables and org image: GitHub Actions on the release. Hubs up to 0.333 treat the `deprecated` field as a hub data error (DCC sessions disappears there). |
| 0.335 | 2026-12-09 | c6283cd (tag `v0.335`) | Secrets and storages (V3-D62, V3-D63), naming (V3-D64), Storage browser with actions everywhere, Add to Home Screen (V3-D65, client API 3.3). 56 wheels (+11: storage, secrets' packages, naming). New third-party wheels on pypi/allowed: boto3 1.44.21, botocore, s3transfer, jmespath, python-dateutil 2.9.0.post0 (all pure Python). `ci all` green except known pollution (reactors.example x2), messages `test_the_message_s_entity_is_a_dropdown_with_its_actions[postgres]` (passes alone, under load) and the hub data test (two hub data files emptied by the full disk, restored before the commit; their tests then passed). Owner hand-checked. `release.py check`; a fresh install from the beta index alone resolves all 56 packages to 0.335. Executables and org image: GitHub Actions on the release. |
| 0.336 | 2026-12-11 | db576fb (tag `v0.336`) | Collections (V3-D66): entity collections and views module, library and the Collections app (Quick Access, collections and views pages, per-user columns and group by, level history), PathCrumbs and EntityPath, `ActionMenu(also=)`, Entity Browser selection in the address, demo data app; client API 3.4. 60 wheels (+4: entity collections module, library and app, demo data app). No new third-party wheels. `ci all` green except known pollution (reactors.example x2) and messages `test_the_message_s_entity_is_a_dropdown_with_its_actions[sqlite]` (all pass alone), and the hub data test (the new library, fixed in db576fb). Not hand-checked as a release. `release.py check`; a fresh install from the beta index alone resolves all 60 packages to 0.336. Executables and org image: GitHub Actions on the release. |
| 0.336.1 | 2026-12-12 | ae3df40 (tag `v0.336.1`) | Quitting TGZR (V3-D68): the agent stops every org client at once (`closing` events), the desktop stays until the agent has exited with a Closing TGZR window; Close now / Ctrl-C kills the clients (runs left alone), Ctrl-C in `tgzr --headless` too; clients in their own process group; the tray click raises a window behind others. 60 wheels. No new third-party wheels. Before it: fast tests of agent, desktop and nice_client, ruff, pyright, docs (no full `ci all`, owner's choice). Hand-checked by the owner (2026-12-12): Quit with several orgs (Closing TGZR window and terminal lines), Ctrl-C then a second Ctrl-C, the tray click raising a window behind others, a start right after a quit without waiting. `release.py check`; a fresh install from the beta index alone resolves all 60 packages to 0.336.1. Executables and org image: GitHub Actions on the release. |
| 0.336.2 | 2026-12-12 | 7660b8a (tag `v0.336.2`) | Naming sub-folders per entity (V3-D69: `NamingScheme.sub_folders`, `FileSpec.folder`, `Located.folder`/`name`/`sub_folder`), `AppUI` for native apps and the service runtime `"app"` (V3-D70), from ANDARTECH's request. 62 wheels (+2: `tgzr.libs.app_ui`, `tgzr.edge.native_apps.blender_ui`). No new third-party wheels. Before it: fast tests of the affected packages (250), the real Blender 5.3 AppUI test, ruff, pyright, docs, skills (no full `ci all`, owner's choice). Not hand-checked as a release. `release.py check`; a fresh install from the beta index alone resolves all 62 packages to 0.336.2 (and `blender_ui` on Python 3.10). Executables and org image: GitHub Actions on the release. |
| 0.337 | 2026-12-13 | 3e978a3 (tag `v0.337`) | Client API 3.5. Entity actions on every entity path (V3-D73, ANDARTECH), entity path search and 50-result pickers (V3-D72), storage local folder marker (V3-D71), Manage > Overview Home section, live entity tile, Processes result viewer; fixes the two skills broken in 0.336.2. 62 wheels. No new third-party wheels. Before it: the affected packages' fast tests for each change, ruff, pyright, docs, skills (no full `ci all`, owner's choice). Not hand-checked as a release. The first upload got 401 (token rotated); uploaded after the owner updated it. A fresh install from the beta index alone resolves all 62 packages to 0.337. Executables and org image: GitHub Actions on the release. |
| 0.337.1 | 2026-12-13 | 0b842ed (tag `v0.337.1`) | Processes: the run's details scroll under a fixed title (an open JSON result overflowed), a Settings page with Wrap lines (a user document); Entity Collections: skipped changes name their entities by path. 62 wheels. No new third-party wheels. Before it: the Processes (11) and Entity Collections (137) tests, ruff, pyright, docs; Processes looked at in a browser (no full `ci all`, owner's choice). A fresh install from the beta index alone resolves all 62 packages to 0.337.1. Executables and org image: GitHub Actions on the release. |
| 0.337.2 | 2026-12-14 | c221196 (tag `v0.337.2`) | Admin UI Modules: the index each module is locked from, a warning off its publisher's main index, Pin to the main indexes (af9b756); Demo Data: one `task` type under shots and assets, the asset task `modeling`, the Entity Types page adds missing parents. 62 wheels. No new third-party wheels. Before it: orgs.org + contract (752 + 3), Demo Data (18), ruff, pyright, docs, skills, when the changes were made (no rerun, owner's choice). A fresh install from the beta index alone resolves all 62 packages to 0.337.2. Executables and org image: GitHub Actions on the release. |
| 0.338 | 2026-12-14 | 69f33c6 (tag `v0.338`) | Settings app (V3-D74, new package `tgzr.edge.nice_apps.settings_editor`): entity tree with override marks, Form / Cascade / Compare, staged saves, Edit settings action; `settings.overrides`, `entry_sources`, `changed_by_name`, `SettingsKeyAt`, schema hints (`x-tgzr-cascading`, `x-tgzr-choices`, `x-tgzr-schema-from`) on the cascading types and naming. 63 wheels. No new third-party wheels. Before it: the affected suites (settings, the app, contract, org, naming, native_apps, examples, tools/tests), ruff, pyright, workspace/schemas/contracts/docs/py310, skills; no `ci all` (owner's choice). A fresh install from the beta index alone resolves all 63 packages to 0.338. Executables and org image: GitHub Actions on the release. |
| 0.339 | 2026-12-14 | 9ad1867 (tag `v0.339`) | Status schemes (V3-D75, new org module `tgzr.orgs.modules.status`): schemes from modules (`basic`, `production`), `status.scheme` by entity type, statuses with code/label/color/meaning, checked on create and `change_status`; module API 2.4 (`ModuleContext.settings`, `entities.status_checks`); status colors and in-place/pending edits in the Entity Browser and Entity Collections; `ColorSelect`, `InlineEdit`, `show_pending` in tgzr.libs.nice; Settings app `x-tgzr-key-choices`. 64 wheels. No new third-party wheels. Before it: the affected suites, ruff, pyright, skills, docs; no `ci all` (owner's choice). First upload got 401: the owner renewed the twine token. A fresh install from the beta index alone resolves all 64 packages to 0.339. Executables and org image: GitHub Actions on the release. |
| 0.340 | 2026-12-15 | 352e187 (tag `v0.340`) | `modules check` (and the admin UI install) sees the built-in modules: installing `status` no longer fails on `entities`; the Hub refuses a non-devpi index listing more than 500 projects (pypi.org) without reading it all; `tgzr.libs.nice.tools.juice` (fireworks, poppers, wave, bursts, springs; reduced motion respected); home screen welcome: the clock greets until every step of "Getting started" is ticked, a Welcome widget, "Welcome to <org>", a settings switch (`show_welcome`, `welcome_steps`). 64 wheels. No new third-party wheels. Before it: the affected suites, ruff, pyright, skills, docs; no `ci all` (owner's choice); welcome hand-checked by the owner. A fresh install from the beta index alone resolves all 64 packages to 0.340. Executables and org image: GitHub Actions on the release. |
| 0.341 | 2026-12-17 | 8c56c33 (tag `v0.341`) | Talky M1–M4 (V3-D76–D80): the `talky` org module and app (panel, pages, mentions, threads, reactions, typing, presence, read markers, retention); avatars (V3-D81, built-in `avatar` module, `/me` gives `member`); presence modes and silenced notifications in the user card (V3-D82, client API 3.7); home screen Attention widget; desktop fixes (refused live topics, sign-out drawers, right drawer padding, wide terms dialog); Talky featured on the Hub. 66 wheels (+ talky module and app). No new third-party wheels. Before it: the affected suites (460), ruff, pyright, skills, hub data, schemas, docs; no `ci all` (owner's choice); hand-checked by the owner except retention, pruning, deleting and image upload. The beta token gave 401 first (owner renewed it). A fresh install from the beta index alone resolves all 66 packages to 0.341. Executables and org image: GitHub Actions on the release. |
| 0.341.1 | 2026-12-17 | f083c11 (tag `v0.341.1`) | Preferences replace Settings in every app's own page, route (`/preferences`), user document and Python names (saved app settings and home screen layouts start over, owner-accepted); `blender_ui` renamed `tgzr.edge.native_apps.blender_appui`, the old name is a deprecated shim (warning on load); Homepage URL of every package is its README; Hub features Discover and Talky (home screen no longer), Talky hub icon, Discover and Talky screenshots (anonymized). 67 wheels (+ `blender_appui`). No new third-party wheels. Before it: the affected suites (entity_browser postgres flakes, passing alone), `release.py check`, hub data; no `ci all` (owner's choice). A fresh install from the beta index alone resolves the packages it pulled (12) to 0.341.1; not all 67 checked. Executables and org image: GitHub Actions on the release. |
| 0.334.1 | 2026-12-08 | 22174fb (tag `v0.334.1`) | Native Apps: `env={"NAME": "value"}` on `run` and `open` (`NativeApps`, `NativeAppsService`): variables for one run, set after the settings' operations; `TGZR_*` names refused (ANDARTECH's relays pass `ANDARTECH_SYMPHONY_REQUEST`). A Native Apps test no longer writes `.pyc` files (a stale one made it flaky). 45 wheels. Released without rerunning the suite (owner's call): the Native Apps, Blender and Processes tests passed (41, real Blender 5.3), lint, types, skills, docs, workspace, `release.py check`; a fresh unpinned install from the beta index alone resolves all 45 packages to 0.334.1. Executables and org image: GitHub Actions on the release (0.334's succeeded). |

V2 orgs and desktops on the same index see 0.300 as the newest version of the same names:
installs with open ranges could upgrade to V3.

`pypi/allowed` (which `tgzr/beta` inherits) was completed on 2026-11-24 for Linux (glibc 2.28 and
2.34+) and Windows, Python 3.12 to 3.14: PySide6 (6.12.0, and 6.9.3 for glibc 2.28), jsonschema,
OpenTelemetry SDK, and the missing wheels of the newest sqlalchemy, psycopg-binary, cffi, httptools,
markupsafe, orjson, pydantic-core and uvloop. A version added there needs wheels for every target:
`uv sync` locks one version for all Pythons and fails on any interpreter it lacks a wheel for.

## Decisions (M7)

- V3-D38 (owner, 2026-11-23, replaces V3-D37): links are between orgs only (the link
  principal); derived membership and cross-org usersets are dropped; people from another org
  are invited like any member; open membership for service and community orgs.
- The link handshake is token-bound both ways (the target checks the requester's published
  `links.org_subject`, the requester verifies the target's `proof` token); a peer subject that
  is a member or service is refused; one established link per pair of orgs.

## Notes for whoever continues

- After a commit, run `uv sync --all-packages`: the editable installs keep the old hatch-vcs
  version and `test_installer.py` then fails on a version mismatch.
- `test_nc_live_org.py::test_environments_through_the_agent_api` can fail under a full
  concurrent run (timing); it passes alone.
- The Entity Collections app's postgres tests fail about one run in three, on a different test
  each time (NiceGUI `list.remove(x): x not in list`); seen on 0.338 too (2026-12-14).

## Next step

**Released in 0.341 (2026-12-17): Talky M1–M4 (V3-D76–D80), avatars (V3-D81), presence modes
and client API 3.7 (V3-D82).** Handoff `tgzr.pm.claude/handoff-2026-12-17-talky-0341.md`.
- Hand-checked by the owner except retention, pruning, deleting and image upload (left to users).
- Next: Talky M5, the S3 blob backend (V3-D47) with a shared boto3 library.
- Leftover test PostgreSQL clusters filled `/tmp` (a RAM disk): delete unused `/tmp/tgzr-org-pg-*`.

**Released in 0.339 (2026-12-14): entity statuses typed by schemes (V3-D75).** Not hand-checked yet in the desktop app. Design:
`tgzr.pm.claude/V3/status.md`, handoff `handoff-2026-12-14-status-schemes.md`.
- Owner's change the same day: "status scheme", not "workflow" (a workflow is another thing that
  uses statuses); a status has a `code`, a `label`, a `color` and a `meaning` (`not_started`,
  `in_progress`, `waiting`, `done`, `error`, `omitted`). After it: status (8), Settings app and
  Entity Collections app 76 passed, the known postgres flake once (passes alone); ruff, pyright.
- Then status colors: `tgzr.libs.nice.controls.color_choice` (`ColorSelect`, `color_dot`); the
  collections views show the status color in status cells, group headers and the cell's select;
  the Entity Browser edits the status in the details pane (label + color shown) and has the
  option `status_color_icons` (off by default: icons in the status color). The browser's
  dialog lives in a holder never redrawn, and reads its write back (`min_position`) before
  refreshing. Checked: entity_browser, entity_collections, status, settings_editor, libs.nice
  (280 passed; the known collections flake twice, green when rerun); the select looked at in
  headless Chromium (dots in the options and the field); ruff, pyright.
- Then the browser made fast again (it waited for `status.choices` before drawing each click):
  it draws first, then reads the choices in the background and paints in place (icon colors,
  the pane's `status_row` refreshable; the pane and its action bar are not drawn again). The
  status module is known from `rt.read_org_modules` (cached). On the org, `status.choices`
  folds once per level (the parent's, or the entity's own when it sets `status.scheme`) on the
  query's connection: `ModuleContext.settings(..., conn=)`. Checked: entity_browser + org API
  (74 passed), status (10), collections status cell.
- Then the edit waits visibly (owner's ask): `tgzr.libs.nice.controls.inline_edit`
  (`InlineEdit`, `show_pending`): a value edited in place (a `ColorSelect` opened at once, or
  an input; choose or Enter saves, Escape cancels), the value asked for dimmed with a spinner
  and no clicks while written, the old one back when refused. The Entity Browser's status is
  edited in place with it (no dialog); after the write it reads the entity back and updates
  the kept rows, the icons and the status row (nothing else is drawn again). The Entity
  Collections view keeps its dialog; the cell then shows the value asked for, pending, takes no
  click, reads its write back (`_read_back`: the query over the projection holding the cell,
  `min_position`) and only then reloads the view; refused, the old value. `_statuses` uses the
  cached `rt.read_org_modules`. Checked: entity_browser (51), entity_collections (50), libs.nice
  `test_inline_edit` (3); the control looked at in headless Chromium (popup opens by itself,
  dimmed pending, Escape, Enter); ruff, pyright.
- New org module `tgzr.orgs.modules.status` (64th wheel): the `status.schemes` extension point
  (`SchemeProvider`; `basic` and `production` shipped), the key `status.scheme` (`by_type`,
  entity type -> scheme, a `CascadingMap`), the queries `status.schemes` and `status.choices`.
  The org refuses a status outside the entity's scheme on create and `change_status`.
- Module API 2.4 (`tgzr.orgs.org`): `ModuleContext.settings(ref, entity_id)`, the extension point
  `entities.status_checks` (`StatusCheck`). Client API unchanged (3.5).
- Settings app: the `x-tgzr-key-choices` hint (a map's entry names from a query), `x-tgzr-choices`
  on map entries. Entity Collections: a status cell offers the entity's scheme.
- Checked: orgs.org, status, naming, native_apps, entity_collections module, tools/tests (789
  passed); status (7), Settings app (19 + schema), Entity Collections app (green but the known
  postgres flake); ruff, pyright, workspace, skills, schemas, contracts, docs, py310. Not
  hand-checked in the desktop.

**Released in 0.338 (2026-12-14): the Settings app (V3-D74).** Not hand-checked yet in the desktop app. Design: `tgzr.pm.claude/V3/settings.md`
("The Settings app"), handoff `handoff-2026-12-14-settings-app.md`.
- New package `tgzr.edge.nice_apps.settings_editor` (63rd wheel, client API 3.5): a tab per key,
  the entity tree with the open key's marks, Form / Cascade / Compare, staged edits saved once,
  `access.check` for write, Edit settings action, contexts `settings_editor.key_toolbar` and
  `settings_editor.compare_toolbar` (item `SettingsKeyAt`).
- `settings` builtin: `settings.overrides`, `entry_sources` in `effective`, `changed_by_name` in
  `levels` (additive). Contract: `SettingsKeyAt`, `OverrideRow`; cascading types carry
  `x-tgzr-cascading` in their JSON Schema; `naming.scheme` carries `x-tgzr-choices` and
  `x-tgzr-schema-from`.
- Checked: the app's tests (17), the affected packages' fast tests, ruff, pyright, workspace,
  schemas, contracts, docs, skills, py310; the page looked at in headless Chromium (Form, Cascade,
  Compare, native apps editing, naming read-only). Not hand-checked in the desktop.

**Built 2026-12-11 (released in 0.337): entity views' group by and path column (V3-D66 addendum).**
- `tgzr.orgs.modules.entity_collections`: `EntityColumn(field="path")` (read-only, codes from the
  top level); a view's default `group_by` (`set_group_by`, event `GroupByChanged` v1, `Created`
  v1 gains `group_by`, migration `entity_collections_0002`); `view_table` takes `group_by` for
  one call, rows get `groups` and are ordered by them; it takes `columns` for one call too
  (`shown_columns`). Library: `table(columns=, group_by=)`,
  `set_group_by`, `create(group_by=)`, FakeOrg.
- App: Columns and Group by on a view's page, kept per user (user document `view_layouts`, a
  `*` badge on the button), Save as view default and Revert to default in their dialog;
  group headers with counts, folding on click; "seen from" is an `EntityPath`; the Columns dialog reorders by
  dragging, and each column kind shows its own inputs (entity: a field select; collection: a
  select of the collections visible from the view's root, then its member fields; the unused
  `_ColumnForm` removed; a collection column's header is `<collection name>.<field>`); `send` now returns True for commands that give no result (Columns' Save reloads at
  once). Earlier the same day: Holding clearable (`MentionPicker(clearable=)` in
  `tgzr.libs.nice`), New view's entity types a completion select.
- New shared widgets: `tgzr.libs.nice.controls.path_crumbs.PathCrumbs` (sections go up, each
  `/` lists the children of the section before it: siblings, or below; no org) and `tgzr.edge.nice_client.entity_path.EntityPath` (it over the org's
  entities, `top=`), next to the mentions pair; in the tgzr-nice-ui and tgzr-nice-app skills.
  Client API raised to 3.4 for it (owner's OK); the Entity Collections app requires `>=3.4`.
  A view's cells are edited by clicking anywhere in the cell (empty ones too); columns as wide
  as their content, the row menu column minimal; the path column `PX/EP01/SH010` (no spaces,
  no wrap). The collection page's "seen from" is an `EntityPath` too. A collection column's cell
  of a non-member the caller may add has `Cell.addable`; clicking it asks "The entity <path> is
  not in the collection <name>, add it?" and adds it at the entity the view is seen from.
  Under a collection's and a view's name: its description; a view's also its properties
  (types, text, status, depth, attribute filters, source collections, order).
  A collection's members show their entity type's icon (no type column) and their path
  (`PX/T1`), code or name: a Path / Code / Name toggle kept per user (user document
  `member_display`); paths are read once per parent. The New collection and New view dialogs
  title the entity they bind to as an `EntityPath`: walking it binds them elsewhere (the view's
  source collections follow). The list's tab and filters are in the URL (`?tab=views&below=1&type=&holding=`: Back returns
  to them); a level's `changed_by_name` (the member's display name, resolved in the org) shows
  instead of the `<issuer>|<subject>` actor;
  a collection's Add button sits by its member count and opens a dialog with the members input
  (Path / Code / Name left of the page's action menu);
  a level's change count opens a dialog listing its history (new query `level_history`, from
  the log: each change in words with when and who), with Go to <level>;
  a Filter input (clearable) after the count on a view (code, name, cells; "n of m") and a
  collection (code, name, label, member values; no drag while filtering); a view's collection
  cell is edited with its type's field (a choice: a dropdown), as in the collection;
  the app is now "Collections"; the list's tabs became pages: Quick Access (`/`, collections and
  views side by side, a column's title opens its page), `/collections` and `/views` (filters in
  the URL, New); "Seen from" there is the path of `?at=` (absent: the context), walking it
  changes the address, never the client's context; New binds to that entity;
  a member's ⋮ menu (collection and view) also shows actions written for an entity, through the
  new context `entity_collections.member_entity` (EntityRef) and `ActionMenu(..., also=[...])`
  (nice_client, client API 3.4, unreleased): Show in Entity Browser, Browse Files;
  action elements waiting for the org's modules now share one read (a page of rows with menus
  read them once per row before, every 30 s); a view page reads the collection types once;
  New beside the Collections/Views title, filters as wide as the row, icons before a
  collection's and a view's name;
  the Entity Browser keeps its selection in the address (`?entity=<id>`, empty: the roots;
  absent: the context), so Back walks the selections; new `nice_client.address.push_address`
  (client API 3.4) moves the address and the sub pages' route without drawing again;
  New collection and New view sit in their tab's panel.
- Checked: the three packages' tests on SQLite and PostgreSQL (migrations included), ci lint,
  types, skills, schemas, contracts, docs, py310, workspace. Not checked: the desktop by hand.

**Built 2026-12-11, not committed: `tgzr.edge.nice_apps.demo_data` (60 members).** Demo entities
to test entity collections with; no org module (the `entities` builtin only). Pages: **Create
Entities** (Create Project: code, name, episodes, shots per episode; Create Episodes and Create
Shots under the current entity, confirmed with its path, codes continuing after the highest:
`EP04`, `SH040`; Create Assets in the current entity's project: `assets`, asset types chars,
sets, props, bg and seven assets, the missing ones only; shots get `shot_task` anim, render,
comp, assets `asset_task` mod, rig, surf) and **Entity Types** (Create episodic project entity
types, the missing ones only: project, episode, shot, shot_task, assets, asset_type, asset,
asset_task). No delete page: the org only archives entities, and the owner dropped it. Plans are pure
(`demo_data.plan`). Checked: its tests on SQLite and PostgreSQL, ci workspace, lint, types, docs,
hub-data check. Not checked: the desktop by hand. Not deployed by any module's
`edge_requirements`: install it in the client yourself (`--dev-repo`, or Manage > Packages).

**Built 2026-12-10, not committed: entity collections and entity views (V3-D66).** Read
`tgzr.pm.claude/handoff-2026-12-10-entity-collections.md` first. Design:
`V3/entity-collections.md`; V3-D66 lists what was settled while building.
- `tgzr.orgs.org`: module API 2.3: `tgzr.orgs.org.levels` (the settings fold's chain, labels and
  field checks, shared), `CommandRejected(reason=)` (the problem's `reason`), `QueryCtx.query`,
  `settings.effective_many`; `entities.search` takes `EntityFilter` (attribute filters, depth,
  `order_by`).
- `tgzr.orgs.contract`: `EntityFilter`/`AttributeFilter`, `cascading.fold_levels`,
  `typed(stored, cls)`; `tgzr.orgs.reactors.sdk`: `reactor.on(EventClass)`.
- New packages (59 members): `tgzr.orgs.modules.entity_collections` (contract + fold, Python
  3.10+), `tgzr.libs.entity_collections` (client API, services, `testing.FakeOrg`, skill
  `tgzr-entity-collections`, Python 3.10+), `tgzr.edge.nice_apps.entity_collections` (the app).
- Checked: ci workspace, lint, types, skills, schemas, contracts, docs, py310; the touched
  packages' tests on SQLite and PostgreSQL. Not checked: the desktop by hand.

**Released 0.335 (2026-12-09): naming (V3-D64) and Add to Home Screen (V3-D65).** Read
`tgzr.pm.claude/handoff-2026-12-09-naming.md` first. Design: `V3/naming.md`.
- `tgzr.orgs.org`: module API 2.2, `SettingsKey(levels="top_level", check=...)`: values on the
  org root and top-level entities only (its direct children, whatever their type). The Entities page hides such a key below top-level entities;
  `settings.keys` gives `levels`.
- New packages (56 members): `tgzr.orgs.modules.naming` (the `naming.scheme` key, the
  `naming.schemes` extension point and query, `default`), `tgzr.libs.naming` (schemes, `Naming`,
  `NamingService`, `testing`, skill `tgzr-naming`, Python 3.10+), the example
  `tgzr.orgs.modules.naming_typed` + `tgzr.edge.naming.typed`.
- `tgzr.dcc.blender.naming` (entities as nested collections); `tgzr.dcc.blender` depends on
  `tgzr.libs.naming`.
- Checked: ci workspace, lint, types, skills, schemas, contracts, docs, py310; the touched
  packages' tests on SQLite and PostgreSQL; `ci blender` with Blender 5.3.1 (snap). Not checked:
  the desktop by hand, Windows.
- Hand checks as actions (V3-D58): the Storage app's browser item menu is the action context
  `storage.item_menu` (an `ActionMenu`, item `StorageItemRef`); its own commands (Open, Details,
  Show on this computer, Copy the local path, Delete) are actions there. The entity browser adds
  Show in Entity Browser (`entity_of(..., allow_partial_match=True)`); the Storage app adds Browse
  Files to the entity browser's details. Client API 3.3 (V3-D65).
- Storage browser, actions everywhere: the folder's toolbar is `storage.folder_toolbar`; Browse
  Files dialog rows have `storage.path_toolbar` (Show in Storage). Paths that do not exist yet
  open anyway (Create Folder, on this computer; missing breadcrumb parts in warning color);
  `?item=<file>` shows a missing file with `storage.missing_item_toolbar` (Create empty file) and
  `storage.missing_item_menu`. The folder's ⋮ (`storage.folder_menu`): New folder, New file,
  Delete. Every creation in the browser is on this computer only. "Show on this computer" is
  now Reveal in File Manager. Browse Files with exactly one storage set on this computer
  opens its browser directly.
- `tgzr.edge.nice_client`: action toolbars (`ActionBar`) show the tooltip on the icon only, as
  menus do; an action without an icon gets `bolt`. No API change.
- Add to Home Screen (V3-D65), client API 3.3: widgets offered for items (`item=`,
  `offered_in=`, `options_for=`, `widget_offers`); the home screen's generic action adds one to
  the current screen. Storage folder tile (folder menu) and Entity tile (row menu, details). App
  shortcuts get an icon color. Show Storage Paths is now Browse Files ("Select storage for
  <entity>").

**Committed 2026-12-09 (b4bd9be): org secrets (V3-D62) and storages (V3-D63).** Read
`tgzr.pm.claude/handoff-2026-12-09-storage.md` first (what was built, checked, decided while
building, and how to check it by hand). Design: `V3/secrets.md`, `V3/storage.md`.
- `tgzr.orgs.org`: the `secrets` built-in (Admin > Secrets, a key per value, grants per secret);
  module API 2.1 (`extension_points`/`contributes`, `access_types`, `ctx.module.secret()`).
- New packages (52 members): `tgzr.orgs.modules.storage` (with NAS), `tgzr.libs.storage` (skill
  `tgzr-storage`, Python 3.10+), `tgzr.edge.nice_apps.storage`, `tgzr.orgs.modules.storage_ftp` +
  `tgzr.edge.storage.ftp`, `tgzr.orgs.modules.storage_s3` + `tgzr.edge.storage.s3`.
- Also: `tgzr.orgs.connect.home` (the apps folder rule), the agent gives runs `TGZR_HOME`, the
  `py310` and contracts checks cover the storage packages, dev deps moto and pyftpdlib.
- Checked: ci workspace, lint, types, skills, schemas, contracts, docs, py310; the touched
  packages' tests (1146 on SQLite and PostgreSQL, after updating the built-in lists for `secrets`). Not checked: the desktop by hand, FTPS and S3 against real servers, Windows.

**Released in 0.334 (2026-12-08), not checked by hand yet: Native Apps (V3-D61, a prototype beside the DCC
system).** Prompted by ANDARTECH's agent and DCC request (`../andartech-request-agent-dcc.md`); the
owner chose a redesign over fixing the DCC system. Design: `tgzr.pm.claude/V3/native-apps.md`.
- New packages: `tgzr.orgs.modules.native_apps` (settings key `native_apps.settings`, the app for
  every member), `tgzr.libs.native_apps` (plugin contract, config, environments, `NativeApps`; the
  `tgzr-native-apps` skill), `tgzr.edge.nice_apps.native_apps` (the NiceApp),
  `tgzr.edge.native_apps.blender` (with its `startup.py`), `tgzr.edge.nice_apps.processes`.
- Changed: `tgzr.orgs.contract.cascading` (cascading settings types); the settings fold cascades
  them, and `settings.Value.set` stores only the fields given (`exclude_unset`, also inside
  entries); the agent's generic runs (`POST /spawn`, `/processes/{id}/terminate`,
  `/processes/{id}/output`, `GET /processes?org=&history=1`), every agent-spawned run now starts
  in its own process group.
- Nothing of the DCC system changed (`tgzr.dcc.*`, launchers, `/run`).
- After review (same day): no runtime package and no `context()` (code inside an app uses the
  run's variables and `tgzr.orgs.connect.script.current`); **editable packages** per computer
  (Native Apps > <app>, `-e` installs in the `--target` environment, `site.addsitedir` in the
  startup); `tgzr.orgs.contract`, `tgzr.orgs.connect`, `tgzr.libs.services` require Python
  >= 3.10 (ruff/pyright targets, `tgzr.tools.devops ci py310`); `resolve(editables=)` in
  `tgzr.libs.package_management`. Open: editable packages on farm nodes (trust: node, org or
  both), decided with the farm runner.
- 2026-12-08: **entries** (batch work): `NativeApps.run/open(..., entry="package.module:function")`
  and `NativeAppsService`; `NativeApp.runs_entries` (Blender: `startup.py` calls it after the
  hooks; background: exits with its code, the window: once it is up); `/spawn` records `entry`
  and gives every run `TGZR_RUN_RESULT`; Processes shows the entry and its result. Blender's
  `--python-exit-code 1` now comes before `--python` (it applies to later scripts). Checked with
  Blender 5.3 in the background; the window case not by hand.
- Checked: the new packages' tests, the agent's fast suite, the settings tests, a real Blender
  5.3 (snap) background run with a startup hook (`TGZR_TEST_BLENDER`). Not checked: Windows
  (taskkill, Blender paths), the desktop by hand, the farm (not built).
- Open: Blender 5.0-5.2 not in the plugin's versions (their Python unchecked); the client's
  settings editor for cascading fields; deep links and relaunch through Native Apps; the farm runner.

**Released in 0.333 (2026-12-01): Discover's TGZR Tech Overview story**
(84a0ca8, `stories/overview/`). One schema (Alice's and Bob's workstations, the Cloud with TGZRid,
the org, the package indexes, reactors and Kitsu as an example) that grows and zooms chapter by
chapter: the org, TGZR, what members share (entities, settings, environments), automation. Parts are
pictograms with a caption; hover or click one for only its connections, their labels and what it is;
a step can open a part (remote). Wording rules from the owner: no rail of orgs ("TGZR connects to
several orgs"), no lock hash outside the lock slide ("the right environment"), "cascading" (or
"inherited" when explaining resolution) instead of "the closest level wins", no other OIDC
providers. The deck also gets a button back to the stories. Checked: Discover tests, lint, types;
the owner checks the story by hand.

**Released in 0.332 (2026-12-01): launchers (V3-D60, ANDARTECH's item 11).** A
binary-started agent knew no DCC: descriptors were read from the agent's own environment. Now:
`DccDescriptor` is `DccLauncher` (base `Launcher`), entry point group `tgzr.launchers` (was
`tgzr.dcc.descriptors`, no alias); a new environment profile `launchers` holds the launcher packages;
the agent builds it, runs `python -m tgzr.dcc.core.probe` there and reads only the catalog it writes
(installs, probes, launch recipes as data), cached in `<home>/launchers/` per lock hash. No default and
no fallback: **an org must add `tgzr.dcc.blender` to its `launchers` profile** (usually at the org root)
or no DCC opens, dev workspaces included. New: `tgzr launchers --org --context [--refresh]`, agent
`POST /launchers`, org `POST /hosts/me/launchers` (host credential: the org root's launchers lock for
`tgzr reactors report-dccs`); a farm job chooses its DCC from the node's latest catalog. Manage's
Environments page always lists `launchers`. Checked: the affected suites; the real-Blender tests
(`-m blender`, incl. the new `test_the_launchers_environment_finds_blender`) not run yet. Dev orgs
(DevOrgV304...) need a `launchers` spec with `tgzr.dcc.blender` after upgrading.

**On `main` since 0.328 (2026-11-29, for 0.329):** the agent's refused refresh token means "sign
in again" and its unexpected errors are logged in `<home>/agent/logs/agent.log` (600f495); `/info`
says client API 3.1 (d3b0c69); the client checks for UI updates by itself (b4d2080); and **the
settings example pair** (39 members): `tgzr.orgs.modules.entity_settings_example` (a settings-only
module: key `entity_settings_example.look`, a color and a tag list, write permission
`entity_settings_example:edit` bound to entity viewers and org members) and
`tgzr.edge.nice_apps.entity_settings_example` (guarded by `modules_available`, shows each field's
origin, Set here, Reset to inherited, follows `settings.Value` and the context). Checked: both
packages' tests (SQLite and PostgreSQL), hub data. Not looked at in a real window yet.

**Read `tgzr.pm.claude/handoff-2026-11-28-M8.md` first** (ANDARTECH's C1 to C6 and M8, built while the
owner was away: not pushed, not released; hand checks and decisions to confirm are listed there).

ANDARTECH's proposals from the Symphony integration (`tgzr.pm.claude/V3/tgzr-core-proposals.md`,
C1 to C6) were answered (`tgzr-core-proposals-reply.md`, validated by ANDARTECH) and decided as
V3-D48 to V3-D53 (decisions.md); milestones.md places them. Built 2026-11-28, not released yet
(the next release, before M8):
- **V3-D50 (C3):** new package `tgzr.libs.plugins` (34 members now), depending on `packaging`
  only: the code of `tgzr.libs.package_management.plugin_manager` moved there with its tests
  (`test_plugins.py`, helper `plugins_samples.py`); the old module re-exports the same objects
  (identity test), and importing the new one loads none of httpx, pydantic, tomlkit, uv
  (subprocess test). `tgzr.edge.nice_client` imports it directly; `ci blender` installs and
  imports it with Blender's interpreter (not run yet).
- **V3-D51 (C4):** `EntityRef` lives in `tgzr.orgs.contract.builtins.entities` (fields default to
  `""`, `label = path or code or id`, `to_json`, `from_json`, `from_row`, `from_path`,
  `PATH_SEPARATOR`); `tgzr.edge.nice_client.context` and `tgzr.dcc.core.runtime` re-export it.
  `DccContext.resolve_entity` uses `from_path`, so a DCC's entity now has its `name`.
  `tgzr.dcc.core` depends on `tgzr.orgs.contract` explicitly.
Then M8, which starts with V3-D48 (`tgzr.libs.services`), then V3-D52, V3-D53, then its own scope.

**M8 step 1, V3-D48 (C1), built 2026-11-28 (owner away; commits allowed between milestones, no push,
no release):**
- New package `tgzr.libs.services` (35 members), no dependencies: `Service` (`self.provider`;
  `self.app` kept), `ServicePriority`, `Provide`, `Provision`, `ServiceRef`, `resolve` (with
  `kind=` naming providers in reasons), `ServiceRegistry` (resolve, ready, build once,
  overrides), `ServicePackage` / `PackageProvider` / `PackageContext`, `load_service_packages`
  (`tgzr.edge.services`). `tgzr.edge.nice_client.services` re-exports it.
- Client: `NiceAppManager` binds through the registry; service packages are bound with the apps
  and set up first (`packages=` in tests; refused ones in `refused_packages`).
- DCC: `DccPlugin.provides` / `requires`, the integration's `PROVIDES`, service packages; loading
  imports, resolves, then registers providers first; `ctx.service(Contract)`; refused service
  packages listed with the plugins.
- Scripts (V3-D54, decided by the agent, to confirm): `tgzr.orgs.connect.script.current`
  (`entity`, `session`, `lock_hash`, `service()`), `AgentLink` / `AgentTokens` moved to
  `tgzr.orgs.connect.agent`; `tgzr run|python --with-services` sets `TGZR_SERVICES=1`.
- Checked: the libs, client, MOTD, DCC and agent tests; `ci types`, `ci blender`, and the real
  Blender 5.3 background test (`TGZR_TEST_BLENDER=.tools/blender/blender-5.3.0-linux-x64/blender
  uv run pytest -m blender packages/tgzr.dcc.blender`): a plugin gets its service from a
  `tgzr.edge.services` package.

**M8 step 2, V3-D52 (C5), built 2026-11-28:**
- `tgzr run|python --background --entry package.module:function`; `POST /run` and
  `ClientAgent.run(..., background=, entry=)`; `GET /processes/{id}?wait=` (`AgentClient.process`,
  `ClientAgent.process`).
- `tgzr.orgs.connect.entry`: `call_entry`, the status file, and the `python` profile runner
  (`python -m tgzr.orgs.connect.entry --entry ...`, with `script.current`).
- DCC: `launch_argv(..., background=)` in the base descriptor; `start` runs `TGZR_DCC_ENTRY` after
  the plugins (`DccRuntime.start_entry`: background then the integration's `exit`, GUI through its
  `schedule`); Blender: `is_background`, `schedule` (a timer), `exit` (`sys.exit`, checked on 5.3);
  the reference entry `tgzr.dcc.blender.example:batch_info`.
- Agent: every run has `<home>/agent/runs/<id>` (`record.json`, `output.log` given to the process as
  a file, `result.json`, `status.json` written by the entry runner); records survive restarts; the
  GC removes old run folders and trims long logs.
- Checked: unit and agent tests (an agent restarted during a run still gives the exit code), the
  real Blender 5.3 background runs through the agent (result file, failing entry, another lock
  hash's file). **Not checked:** GUI-mode entries (no display here), Windows.

**M8 step 3, V3-D53 (C6), built 2026-11-28:**
- `tgzr.dcc.core.services`: `WorkFiles`, `DccUI` (`ask` with `on_done`), `Progress`, `InputRequired`,
  `form_fields` (the field subset, `pydantic_ui` conventions), `form_values`, `HeadlessUI` (JSON lines)
  and the script-only service package `HEADLESS_UI` (entry point `dcc_headless_ui`).
  `ServicePackage.runtimes` (client, dcc, script) and `load_service_packages(runtime=)`.
- `tgzr.dcc.blender.services`: `BlenderWorkFiles`, `BlenderUI` (background: headless; GUI: popup,
  window manager progress, `ask_operator` dialog); `PROVIDES` at DEFAULT.
- Checked: unit tests; real Blender 5.3 background: defaults, notify/progress lines, ask and
  `InputRequired`, the dialog's operator executed directly, save/open/new, a PROD plugin replacing
  `WorkFiles`. **Not checked:** the GUI paths (popup, progress, the dialog) — no display here.

**M8 step 4, jobs and job tokens (V3-D27, V3-D33), built 2026-11-28:**
- New package `tgzr.orgs.modules.jobs` (36 members): contract (`SubmitJob`... `FARM_COMMANDS`, `JobRow`,
  `jobs.get|list|lost|token`), server (aggregate `jobs.Job` with attempt fencing, throttled `Progressed`
  and `Alive`, projection `jobs.jobs`, migration `jobs_0001`, schemas), watchdog
  (`python -m tgzr.orgs.modules.jobs.watchdog`, extra `[watchdog]`), hub data, the `tgzr-farm-jobs` skill.
- Org: `tgzr.orgs.org.job_tokens` (Ed25519, setting `job_signing_key` / `secrets/job_signing_key`,
  generated when unset; `job_token_hours`), `GET /.well-known/jwks.json`, `Principal.job_id`,
  `Authenticator.authenticate(..., allow_job=)`, the API takes job tokens on `POST /commands` and
  `GET /locks/...` only, the command bus checks the token's commands and job, the query bus refuses them.
- The Blender example's Submit render uses the contract (the session's lock hash, entry
  `tgzr.dcc.blender.example:render`); `tgzr.dcc.blender[example]` adds the jobs contract.
- Checked: the jobs tests on SQLite and PostgreSQL (events, fencing, throttling, idempotent retries,
  permissions, the watchdog, job tokens in process and through the API).

**M8 step 5, the Deadline adapter and runs by lock hash, built 2026-11-28:**
- New package `tgzr.farm.deadline` (37 members): `submit.submit` (a CommandLine job running
  `tgzr run --lock <hash> ...` with `TGZR_JOB_TOKEN`; records `external_id`), `DeadlineWebService`,
  `events.TgzrJobEvents` (standard library only), the plugin files (`plugin/TGZR/TGZR.py`, `.param`),
  `tgzr-deadline install-plugin <repository>`.
- Agent: `tgzr run --lock` / `--env`, `tgzr envs ensure --lock`, `POST /run {lock_hash, job_token}`;
  with `TGZR_JOB_TOKEN` the lock is fetched with the job's token and the DCC install chosen from the
  lock's header (`choose_dcc_for_lock`).
- Checked: the Deadline tests (job documents, submit against a fake Web Service, the event logic
  against the org's API with the job token, a requeue as attempt 2, the installer) and the agent
  tests. **Not checked:** a real Deadline repository and worker (owner).

**M8 step 6, running reactors (first part), built 2026-11-28:**
- `org.Reactor` (builtin `org`): `declare` (accepted publishers, an active service), `update`, `remove`;
  heartbeats in `org_reactor_heartbeats` (`POST /admin/reactors/{name}/heartbeat`, its own service only);
  `org.reactors` with health (behind, online within 90 s); `tgzr.orgs.org reactors declare|list|remove|export`;
  `tgzr.orgs.org.reactor_exports` (compose, systemd, WinSW).
- SDK: `TGZR_REACTOR_NAME` turns on heartbeats (`OrgSession.reactor_heartbeat`).
- Admin UI: the Services page lists the declared reactors with their health (online, events behind,
  offline since, never seen); NiceGUI simulation test.
- **Not built (open, recorded in decisions.md):** the org-side and agent supervisors (how a machine gets
  the service's secret) and the admin notification when a reactor goes offline.

**V3-D55, built 2026-11-29 (unreleased, for 0.329):** services and supervised reactors without IdP clients.
- Service credentials issued by the org (`services create`, `rotate`; `org.Service.CredentialIssued`), org-signed
  service tokens (`tgzr.orgs.org.service_tokens`, `POST /services/token`), `ClientCredentials.for_org` for
  `tgzr-svc-` ids. IdP-client services keep working (`--idp-client`, deprecated).
- Hosts: `org.Host`, `org:self#reactor_host`, `POST /hosts/enroll`, `GET /hosts/me/reactors`,
  `POST /reactors/{name}/token`; tokens of supervised reactors re-checked per request.
- Supervisors: `tgzr.orgs.connect.supervisor`, `tgzr.orgs.org reactors supervise`, `tgzr reactors
  enroll|supervise|forget`; `FileTokens` / `TGZR_REACTOR_TOKEN_FILE` in the reactor SDK.
- Admin UI: Services page issues org credentials by default.
- Checked: service credentials, hosts, the supervisor core (stand-in reactor processes), CLI, admin UI.
  **Not checked by hand:** a real reactor supervised by `tgzr reactors supervise` and by the org-side supervisor.

**Settings (V3-D49), the core, built 2026-11-28:** `settings.md`'s open points settled (no dict merge,
client forms from the JSON Schema subset, on-demand reads in DCCs and scripts, levels with who/when).
- Builtin `settings` (`tgzr.orgs.org.builtin.settings`, reserved namespace): `settings.Value` (Set,
  Unset), projection `settings.values` (column `data`), the fold (defaults, org root, ancestors, entity;
  stale fields skipped and reported), queries `settings.keys|effective|levels`, per-level permission
  checks (the key's own or `settings:read` / `settings:write`), schemas.
- `Module(settings=[SettingsKey(ref, title=..., read=, write=)])` (checked: every field has a default,
  namespace, JSON Schema), `tgzr.orgs.contract.SettingsKeyRef`, `OrgSession.settings` /
  `settings_explain`, `DccContext.settings`, `ScriptContext.settings`, `AppContext.settings` (cached in
  `ClientRuntime.settings_cache`, cleared by the manage app's `@on_org_events("settings.Value")`).
- Skills: tgzr-org-module (declaring keys), tgzr-nice-app, tgzr-dcc-plugin.
- Admin UI: the Entities page shows "Settings of <level>" (each field's value and origin, a JSON value to Set
  here, Reset to inherited; tested with the NiceGUI user simulation, not looked at in a real window).
- **Not built:** the client's Manage view editor.

Read `tgzr.pm.claude/handoff-2026-11-27-discover.md` first (0.327: the Discover app, presenting, desktop fullscreen; what to check by hand).
Read `tgzr.pm.claude/handoff-2026-11-25-b.md` first (0.311: the Basic Entity Browser, `tgzr-drawer`;
the owner's layout checks), then `handoff-2026-11-25.md`.
Released in 0.320 (checked by hand 2026-12-01): `entities.search` takes `under` (descendants
only, through `entities_ancestors`) and `offset` (pages; order `depth, code, id`); `type` already
existed. The Entity Browser's search has a scope toggle (setting `search_under_selected`) and
a type menu in the field; its results sit above the columns (left of the full-height details
pane), with previous / next page buttons (page size `search_limit`), clicks select like a column
click, Escape or ✕ closes.
Against an org up to 0.311 (fields ignored) the browser drops results outside `under` from their
paths, and a repeated first page ends the paging.
In 0.320 too: the admin UI's Entities page sets a type's icon (Material name,
with a preview) when defining it, shows each type's icon, and edits a type's title, icon and
allowed parents in a dialog (`update` re-sends the current schema and code pattern).
In 0.320 too (V3-D40, checked by hand 2026-12-01): `NiceApp.modules_available(specs)` /
`missing_modules(specs)` guard pages that need org modules (specs over module namespaces and
module versions, `tgzr.libs.package_management.org_modules`; the org's list from `/info`, kept
30 s). Hub data `org_modules` and `[permissions]` (permission → why): the hub's app page lists
them, warns when the org lacks a module, marks the permissions the org grants the user across
the org (`access.check` on `org:self`: roles and relation bindings, so `entities:read` for members);
`hub-data init/check` show them. A hub up to 0.311 reports a hub data problem for a package using
them (`HubData` forbids unknown fields); a catalog that cached such a wheel keeps that entry.
In 0.320 too: the hub's app page says when the installed version is editable
(`PackageStatus.editable`, from `direct_url.json`), and under `--dev-repo`
(`PackageInstaller.dev_environment()`, lock hash "dev") warns that Get / Update / Remove are saved
but only apply when TGZR runs without it; the overlay no longer offers a restart there.
In 0.320 too (checked by hand 2026-12-01): the client header's app items wrap (the
header grows; Quasar's layout moves the page and drawers down); both drawers resizable by their
inner edge (`tgzr.libs.nice.layout.resize_handle`, also used by the Entity Browser's columns;
220/300 px at first, 160-640, kept per window until restart); the desktop rail has Hide and Quit
(asks first); `tgzr` says when it waits for the previous agent to finish closing its orgs.
In 0.320 too: `tgzr.edge.nice_apps.basic_entity_browser` is renamed
`tgzr.edge.nice_apps.entity_browser` (app and entry point `entity_browser`, URLs
`/apps/entity_browser`, `EntityBrowserPlugin`). Users who got 0.311's from the hub keep the old
package (never updated): remove it and get "Entity Browser" again; their display options go back
to the defaults once (the user document is the app's).
Released in 0.321: the hub has a **Settings** page with **Clear cache** (`Catalog.clear()`,
`HubSource.clear_cache()`, refused while a refresh runs): a hub up to 0.311 cached 0.320's Entity
Browser with a hub data problem (`[permissions]` unknown to it) and no icon, and the catalog never
reads a release twice. More options will go on that page.
Released in 0.321 (V3-D41, checked by hand 2026-12-01): packages add themes (entry point group
`tgzr.libs.nice.themes`; `installed_themes()`, `available_themes()`, `load_theme()` for an exported
JSON), read-only next to the built-ins; `Branding.default_theme` is the theme new users start on;
the client loads the saved theme config leniently (`ThemeManager(lenient=True)`: a removed theme
falls back to the default, a clashing user theme becomes "<name> (mine)"), so the user's own
themes are never dropped; theme packages are "Look and feel" in the hub. The example branding
declares "My Studio" and makes it the default: in this workspace (`uv sync --all-packages`
installs it) the client starts on it.
Released in 0.322 (found on andarta): the agent installed a UI lock with the indexes in a
different priority than the org resolved it (`--index` for each vs the resolver's `--default-index`
first, searched last). With `andartech-nice-apps-prodtools` on both `tgzr/beta` (old copies) and
`andartech/beta` (0.320), every build of andarta's lock failed, silently (the background build
ignored errors), so the client said "restart needed" forever. Now both use
`resolve.index_args`; a failed background build is logged, recorded with uv's cause
(`UiChain.build_errors`, `ui_failed` in `GET /clients`), shown on the Updates page (no false
"update available") and tried again after 15 minutes. The stale copies on `tgzr/beta` are worth
removing anyway.
Released in 0.323 (found on miyu): with the user's own packages (an overlay), the client
compared the org's UI lock (never has them) with the running hash: "update available" forever.
The agent now records the org's lock it derived an environment from and that environment
(`UiChain.org_lock`, `target`; `ui_org_lock`, `ui_target` in `GET /clients`); the client compares
against those (the old rule only with an agent up to 0.322). Manage → Packages shows Restart once
the agent reports the new environment built (`UiEnvironment.next_state()`; a restart before would
start the old one). The hub's Discover browses by publisher and by source index.
Released in 0.324 (V3-D42, checked by hand 2026-12-01): the hub advertises org modules and reactors
(`Kind.REACTOR`, entry point group `tgzr.orgs.reactors`; `PRODUCT_KINDS` lists them,
`INSTALLABLE_KINDS` does not): every card shows its kind as a chip, a type filter on Discover and the topic,
publisher and source pages, the choice kept from page to page until restart (`state.kind_filter`,
not saved) ("Everything" replaces "All apps" + "Look and feel"); a module's page
says whether the org has it (hub data `namespace`, else the entry point name) and gives the
requirement for the admin, a reactor's the `uvx` command. Tasks, Directory, Community and the
example reactor ship hub data; so does `tgzr.dcc.core` ("DCC sessions", namespace `dcc`), which
was listed as "Core": modules and reactors are now listed only with hub data, a missing title
falls back to the package name (not its last word), the module requirement shows `[org]` when
the package has that extra (`CatalogEntry.extras`), and `tools/tests/test_repo.py` requires hub
data (title, tagline) for every package the hub lists. A hub that cached those wheels before
needs Settings → Clear cache (the catalog never reads a release twice).
Released in 0.325 (checked by hand 2026-12-01): V3-D43, the hub shows an app's client
services: hub data `[services]` (`provides`, `requires`: contract -> title) written by
`tgzr.tools.devops hub-data sync` (imports the apps with `uv run` in the project; keeps reworded
titles), checked by `hub-data check` and `tools/tests` (the core apps synced); a Services section
on the app page with links both ways. The catalog counts its readers (`READER_VERSION` 2): an entry
an older hub read is read again (the cache is shared by the home's org clients). V3-D44: a tie
between brandings uses the first by entry point name, with a warning (andarta failed to start
with its own branding and the example one).
Released in 0.326 (checked by hand 2026-12-01): **messages** (V3-D45). Module `tgzr.orgs.modules.messages`
(`messages.Message` the sender's copy, `messages.Delivery` one per recipient, fanned out by a
reaction; read receipts = delivered + first read; categories and archive are the recipient's;
remote UI bodies need `messages:send_ui`) and app `tgzr.edge.nice_apps.messages` (Inbox in a
splitter, Outbox with receipts, Settings, `widget:messages:unread`, per-category unread counts in
the header (Settings), the mini inbox in the right drawer, `MessageService`). Platform: `@app.on_org_events` (one SSE stream per client, debounced),
`org.lookup` (by name, a group's members, or `ids` for names) + `MentionInput`/`MentionPicker` +
`org_suggest` / `org_resolve` (people, groups, entities), `DocumentPush.connected`,
`ModuleContext` people API (`member_id`, `member_names`, `active_members`, `group_members`,
`allows`), remote UI `confirm_actions`. Skills: `tgzr-org-module` "Per-member data",
`tgzr-nice-app` "Sending messages from an app". To check by hand on DevOrgV31 with two members.
0.306 was validated by hand by the owner. Owner decision (2026-11-24): the agent does **not** take
a ready pending UI environment at a cold start (D63 unchanged).

Released in 0.307: the window's close button hides TGZR to the tray (it closes
only when the system has no tray); the tray's **Quit** closes the desktop and stops the agent
(new user-only `POST /shutdown`, `AgentClient.shutdown()`), which stops every org client and the
badge subscriptions. An agent up to 0.306 has no `/shutdown`: Quit then leaves it running.
The tray menu lists every org and "Manage…" (they act like the rail's buttons and bring the
window up) and shows or hides the org rail, which is **hidden by default** (kept in
`<home>/desktop` state with the last org; not offered with `--single`).
The rail (now 120 px wide) and the tray show each org's name, read from its public `/info`
(`fetch_org_info`) at each start and stored in the home; the host until it is known.
`ensure_running` no longer times out when `tgzr` starts while an agent is still stopping (it
holds `agent.lock` until its clients stop; the new agent exited on `AlreadyRunning`): it starts
the agent again once the lock is free.

Released in 0.308:
- **First-run splash:** new member `tgzr.edge.bootstrap` (29 wheels per release now). The
  executable embeds Python (`PYAPP_DISTRIBUTION_EMBED`) and installs only that launcher, run with
  `PYAPP_EXEC_CODE` and the build's index; it installs `tgzr.edge.desktop==<its version>` behind a
  Tk splash (logo on `#121212`, spinner, uv's step), commands get the console. Checked with a
  Linux trial executable (0.308.dev8, fresh PyApp dir): splash, desktop up after 37 s with an empty
  uv cache, next start immediate. The `executables` workflow checks both packages are on the index.
  On Linux the standalone Python's Tk uses core X fonts: splash texts stay Latin-1.
- **`tgzr --help`** lists `--home-dir` and every agent command; the agent commands' options have
  help texts. Not `self update`: PyApp's reinstalls the baked-in requirements file, pinned
  (`tgzr.edge.bootstrap==<v>`), so it never reaches a newer version (`self_cmd/update.rs`). Updating
  is downloading the new executable, until `tgzr self update` is fixed (unpinned requirement, or our
  own download-and-replace). Each version installs in its own PyApp folder
  (`pyapp/<project>/<distribution id>/<version>`); old ones are never removed.

Released in 0.309:
- **The splash stays until the shell is shown** (0.308 left 3 s on Linux, 5 s on Windows of
  nothing): the splash is its own process (`python -m tgzr.edge.bootstrap.splash`, fed on stdin:
  `line`, `start`, `fail`; closes at the end of its input), and the launcher closes it from the
  new `tgzr.edge.desktop.startup.when_shown` hook, which `run_window` calls after `show()`. uv
  installs with `--compile-bytecode`. Linux trial (0.309.dev1, fresh PyApp dir): no gap between
  the splash and the window.
- **A second `tgzr` shows the running desktop** (it used to exit silently): `run_window` hands
  every start to it (`desktop_open("")`, an empty link only shows the window), and on Windows
  passes on its foreground right (`AllowSetForegroundWindow`). Linux trial: hidden in the tray,
  shown and focused in 0.74 s. A running desktop up to 0.308 ignores the empty link.

Released in 0.309.1:
- **Windows: no console window per org client** (owner report on 0.309: an empty console opened
  with each client; closing it killed the client, exit code 0xC000013A). The agent was started
  with `DETACHED_PROCESS` (no console), so every console program it starts (the client's
  `python.exe`, uv) got a console of its own. Now `CREATE_NO_WINDOW`: a hidden console its
  children share (`server._spawn`; also `home_manager.spawn_detached`). Takes effect once the
  agent restarts (tray Quit).

Released in 0.309.2:
- **Windows: the console window per org client, really fixed** (owner report on 0.309.1: still
  there). The executable runs `pythonw.exe`, a GUI program, and Windows ignores
  `CREATE_NO_WINDOW` for those: the agent still had no console. The desktop now starts the agent
  with the `python.exe` next to it (`server.console_python`), which gets the hidden console.

0.309.2 was validated by hand by the owner (2026-11-25, Linux and Windows).

In order (details in the 2026-11-25 handoff):
1. The GitHub CI jobs are gone (V3-D46, 2026-11-28): GitHub Actions only builds the release
   artifacts (`executables.yml`, `image.yml`); the checks run here with
   `uv run tgzr.tools.devops ci all` (fast suite, PostgreSQL included: green on 2026-11-28;
   `--slow`: green after a `uv sync`). Still to run once: `ci blender` (downloads Blender 5.3)
   and `ci audit`. The org image builds and runs here: `image build --version 0.327` and
   `image build --local`, both smoke-tested.
2. M8 (headless-and-farm.md).

To do (owner, 2026-11-25): **hub: a "Check for updates" button.** The hub has no manual
refresh: a hub page re-reads an index only when its cache is older than 15 min
(`REFRESH_EVERY`, `hub/source.py`), and the read times are kept in `<home>/cache/hub/catalog.json`,
so a restart doesn't refresh either. A just-released version can stay hidden for up to 15 min.
The button calls `HubSource.refresh(force=True)` (exists, unused by the UI); the page already
shows "refreshing" and updates itself when the refresh ends.

Deferred (owner, 2026-11-25): `tgzr self update` never reaches a newer version (pinned
requirements): fine for now. Also open: old PyApp version folders are never removed; normal
starts show nothing for 1-3 s (no splash after the first run).

Open from M7: revocation notices are retried while the org runs, not across a restart.
