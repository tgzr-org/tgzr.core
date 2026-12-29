# tgzr.orgs.org

The Collaboration Platform's **org**: a self-hostable Python backend
that each organization runs to hold its private data, run trusted organization modules
and serve desktop apps.

- An event-sourced core: an append-only log is the source of truth, and tables are projections.
  - Built on [`tgzr.orgs.eventstore`](../tgzr.orgs.eventstore): the tables `events`,
    `followers`, `dead_letters`, `idempotency`, `subject_keys` and `erased_subjects` are
    created by the org's core migration.
  - Projections and reactions run as followers on one scheduler. A poison event halts a
    projection; a reaction parks it in the dead letters and goes on. The `followers` CLI
    group and the admin UI's Followers page (permission `org:followers:admin`) inspect,
    retry, resolve, skip, resume and rebuild them.
  - Events are public API with committed JSON Schemas (`schemas export|check`).
  - SQLite by default; PostgreSQL with the same code.
- Extensible through ordinary Python packages ("modules"), which can build on each other's events.
  A module may also run a background task while the org is up (module API 3.2).
- One HTTP API for every module (api.md): `POST /commands` and `POST /queries` envelopes,
  `Idempotency-Key` on commands, RFC 9457 problem documents, event JSON Schemas at
  `/schemas/<type>/v<N>`. Typed access comes from each module's contract (`contract.py`,
  `CommandRef`/`QueryRef`), not from OpenAPI.
- Services (reactors, integrations) authenticate with OAuth client credentials at the org's IdP
  (`tgzr.orgs.org services create`, admin UI Services page); V2's org API tokens are gone.
- OIDC resource server with deny-by-default authorization by relations (V3-D84): who holds which relation on what (`org:self#admin@group:admins#member`), with groups of members, stored in the org as events and edited at runtime, like org membership (invite by email into groups, first verified sign-in binds the identity, suspend, remove; built-in `org` module). `.env` only seeds the first relations (`ACCESS_SEED`) and names the first admin.
- Modules can ship UI pages (remote_ui documents from `tgzr.libs.nice`) that clients render.
- Optional browser admin UI at `/adminui` (NiceGUI, extra `tgzr.orgs.org[admin-ui]`), including module install, upgrade and uninstall: `run` supervises the org and restarts it to apply them (D47).
- Optional blobs in an S3-compatible bucket (`BLOB_STORE=s3`, extra `tgzr.orgs.org[s3]`, `init --s3`; V3-D47).
- Client introspection: `/me` (who you are, your groups, relations and permissions) and `/modules` (what each module offers and what you may call).
- User documents (built-in `user_documents` module): what a member's edge apps keep for them (settings, the client's theme), private to the member, with revisions, synced by the clients across the member's machines.
- Realtime, resumable Server-Sent Events subscriptions (`GET /events/stream`), filtered by access.
- `/health` reports each follower and the dead letter count; `/metrics` (Prometheus) when
  `TGZR_TELEMETRY_METRICS_ENABLED=true`.
- Per-person encryption of personal data, with erasure by key destruction.

## Repository

This package lives in `packages/tgzr.orgs.org` of the tgzr.core monorepo.

| Path | What |
| --- | --- |
| `src/tgzr/orgs/org/` | The org |
| `src/tgzr/orgs/org/builtin/schemas/events/` | JSON Schemas of the built-in modules' events (`tgzr.orgs.org schemas export`) |
| `tests/` | The test suite (SQLite and PostgreSQL), including end-to-end tests of the first-party modules and of `tgzr.orgs.connect` |
| `src/tgzr/orgs/org/agent_skills/tgzr-org-module/SKILL.md` | Writing modules (an agent skill, also for humans; synced into module projects by `tgzr.tools.devops skills sync`) |
| [`deploy/`](../../deploy) | `Dockerfile` (the image published as `ghcr.io/tgzr-org/tgzr-org:<version>`, deployed on CapRover with `caprover deploy -i`), `docker/entrypoint.sh`, `docker/Dockerfile.wheels` (an image of the checkout's code), `compose.yaml`. Built and checked with `tgzr.tools.devops image build` and `image smoke` |
| [`docs/deployment.md`](../../docs/deployment.md) | Operator guide |
| [`docs/security-review.md`](../../docs/security-review.md) | External review packet (review still **pending**) |
| [tgzr.pm.claude](https://github.com/tgzr-org/tgzr.pm.claude) | The design (V3), decision log and handoff notes |

Related packages in this repository:

| Package | What |
| --- | --- |
| [`tgzr.orgs.modules.directory`](../tgzr.orgs.modules.directory), [`tgzr.orgs.modules.tasks`](../tgzr.orgs.modules.tasks), [`tgzr.orgs.modules.community`](../tgzr.orgs.modules.community) | First-party modules (tasks builds on directory) |
| [`tgzr.orgs.eventstore`](../tgzr.orgs.eventstore) | The event store and the follower scheduler |
| [`tgzr.orgs.contract`](../tgzr.orgs.contract) | The light contract: envelopes, problems, `CommandRef`/`QueryRef`, events, builtins' contracts |
| [`tgzr.orgs.connect`](../tgzr.orgs.connect) | `OrgSession` (typed commands and queries, SSE stream), PKCE sign-in, client credentials. `tgzr.orgs.org login` uses it |
| [`tgzr.orgs.reactors.sdk`](../tgzr.orgs.reactors.sdk), [`tgzr.orgs.reactors.example`](../tgzr.orgs.reactors.example) | Reactors: external processes reacting to the org's events |

The generated client SDK (`tgzr.orgs.client`) and the old desktop client
(`tgzr.edge.home`) are not part of tgzr.core (V3-D10, V3-D29).

## Installation

```sh
uv add tgzr.orgs.org                 # the org
uv add "tgzr.orgs.org[admin-ui]"     # + the browser admin UI
uv add "tgzr.orgs.org[s3]"           # + blobs in an S3 bucket (BLOB_STORE=s3)
```

An operator does not install the org into an existing project. `tgzr.orgs.org
init` creates a dedicated org project (its own environment, settings,
secrets and data directory), and `tgzr.orgs.org modules install` manages the
modules inside it. See `docs/deployment.md`.

## Development

Work from the root of the tgzr.core monorepo, where `uv sync --all-packages`
installs every package editable:

```sh
uv sync --all-packages
uv run pytest packages/tgzr.orgs.org                     # every test runs on SQLite and PostgreSQL
uv run pytest packages/tgzr.orgs.org -m "not slow"       # skip the tests that build real uv environments
TGZR_REQUIRE_PG=1 uv run pytest packages/tgzr.orgs.org   # a missing PostgreSQL server is an error, not a skip
uv run pip-audit --skip-editable                         # dependency audit
```

The PostgreSQL tests start a local server through the `pgserver` dev
dependency, or use `TGZR_TEST_PG_URL` when it is set.

The CLI and installer tests create org projects from the package folders next
to this one (`packages/tgzr.orgs.connect`, `packages/tgzr.orgs.modules.directory`, ...).
Set `TGZR_PACKAGES_DIR` if they live elsewhere.

### A development org

An org project is a deployment folder, not a package. Its `pyproject.toml`
lists what to install (`tgzr.orgs.org` or `tgzr.orgs.org[admin-ui]`, `tgzr.orgs.connect`
and the modules) and where to install it from. `tgzr.orgs.org init` writes it.
`--editable-packages-dir` makes it install `tgzr.orgs.org` and `tgzr.orgs.connect`
editable from your checkouts (`[tool.uv.sources]`), and accept local modules:

```sh
# from the monorepo root
uv run tgzr.orgs.org init ../ORGS/dev-org --organization DevOrg --admin-ui --editable-packages-dir packages
cd ../ORGS/dev-org
uv run tgzr.orgs.org modules install ../../tgzr.core/packages/tgzr.orgs.modules.directory   # added editable, like the org
uv run tgzr.orgs.org modules install ../../tgzr.core/packages/tgzr.orgs.modules.tasks
uv run tgzr.orgs.org migrate
uv run tgzr.orgs.org run                 # http://127.0.0.1:8080/docs
```

`tgzr.orgs.org modules install` wraps `uv add`. It also backs up the database,
checks trust and compatibility in a fresh process (rolling back on failure)
and runs the module's migrations; plain `uv add` skips all of that.

With your identity provider configured in `.env` (see `docs/deployment.md` §5 at the repository root),
`uv run tgzr.orgs.org login` signs in like a desktop app and explains the token;
`tgzr.orgs.org check-token <token>` explains any token.

### Followers and event schemas

```sh
uv run tgzr.orgs.org followers list                 # every follower: kind, position, lag, status, last error
uv run tgzr.orgs.org followers dead-letters         # parked events (reactions' failures, skipped events)
uv run tgzr.orgs.org followers retry <id>           # re-run a parked event
uv run tgzr.orgs.org followers resolve <id>         # mark a dead letter as handled by hand
uv run tgzr.orgs.org followers skip <name>          # park the event a halted follower is stuck on, and resume it
uv run tgzr.orgs.org followers resume <name>        # let a halted follower try again (after a fix)
uv run tgzr.orgs.org followers rebuild <name>       # empty a projection's tables and replay the log
uv run tgzr.orgs.org schemas export [MODULES...]    # write the current event JSON Schemas next to the module code
uv run tgzr.orgs.org schemas check [MODULES...]     # fail when a committed schema is missing, stale or changed incompatibly
```

Each module commits its event schemas in its package, under
`schemas/events/<event type>/v<N>.json` (for example
`packages/tgzr.orgs.modules.directory/src/tgzr/orgs/modules/directory/schemas/events/`).

## Versioning

Every tgzr.core package has the same version, taken from the repository's git
tag (`vX.Y.Z`) through [hatch-vcs](https://github.com/ofek/hatch-vcs) (lockstep,
V3-D3); there are no per-package tags. It is written to
`src/tgzr/orgs/org/_version.py` at build or install time, and that file is not
committed. `tgzr.orgs.org.__version__`, `/info` and the admin UI all report it.
Releases are made with `tools/release.py` at the repository root.

The `deploy/Dockerfile` installs a released version from the package index
(`tgzr.tools.devops image build --version X`); `deploy/docker/Dockerfile.wheels` installs
wheels built from the checkout (`tgzr.tools.devops image build --local`). See
[docs/deployment.md](../../docs/deployment.md).
