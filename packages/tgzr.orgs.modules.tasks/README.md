# tgzr.orgs.modules.tasks

A first-party [tgzr.orgs.org](../tgzr.orgs.org) module: **tasks assigned to people from
the [directory](../tgzr.orgs.modules.directory)**.

It is also the reference for building on another module the way the spec
intends (rule 1):
- it never commands `directory` aggregates or reads `directory` tables;
- it reads `directory` events into its own projection, which holds the
  assignees' names;
- it reacts to `directory.Person.Archived` by unassigning that person's open
  tasks with its own commands.

## What it provides

Namespace `tasks`, publisher `platform`, org module API `>=1,<2`, requires the
`directory` module.

**Aggregate** `tasks.Task` (read permission `tasks:read`)

| Event                    | Data          |
|--------------------------|---------------|
| `tasks.Task.Created`     | `title`       |
| `tasks.Task.Renamed`     | `title`       |
| `tasks.Task.Assigned`    | `person_id`   |
| `tasks.Task.Unassigned`  | `reason`      |
| `tasks.Task.Completed`   | none          |

**Commands** (all need `tasks:write`)

| Command    | Payload                          | Notes                                              |
|------------|----------------------------------|----------------------------------------------------|
| `create`   | `title`, optional `assignee_id`  | creates a `Task`; the assignee must be a known, active person |
| `rename`   | `title`                          |                                                    |
| `assign`   | `person_id`                      | rejected if the task is done or the person unknown or archived |
| `unassign` | `reason` (default `"manual"`)    | idempotent                                         |
| `complete` | none                             | idempotent                                         |

**Query** `board` (permission `tasks:read`): `assignee_id`, `include_done`
(default `false`). Returns `id`, `title`, `done`, `assignee_id`,
`assignee_name` and `version`. `assignee_name` is `null` if the task is
unassigned or the person was erased.

**Projection** `tasks.board` (tables `tasks_*`, Alembic migrations in
`src/tgzr/orgs/modules/tasks/migrations/`). It also follows `directory.Person.*` events.

**Reaction** on `directory.Person.Archived`: unassigns the person's open tasks
(reason `"assignee archived"`).

## Installing it in an org

`tgzr.orgs.modules.directory` must be installed too. `tgzr.orgs.org modules install` resolves
the whole set at once:

```bash
uv run tgzr.orgs.org modules install tgzr.orgs.modules.tasks
uv run tgzr.orgs.org modules install <path to>/packages/tgzr.orgs.modules.tasks     # local checkout (needs TGZR_ORG_ALLOW_LOCAL_MODULES=true)
uv run tgzr.orgs.org migrate
```

Then grant relations on the projects (admin UI Access page): `viewer` reads the
tasks under a project, `contributor` assigns and completes them, for example
`entity:<project id>#contributor@group:compositors#member`.

## Using it from a client

The generated client SDK (`tgzr.orgs.client`) is not part of tgzr.core
(V3-D10). Typed module contracts and `OrgSession`, the way to call this module
from Python, arrive in milestone M2. Until then, call the org's HTTP API
(see its `/docs` page) with a token from [tgzr.orgs.connect](../tgzr.orgs.connect).

An example reactor reacting to task events from outside the org
(`tgzr.orgs.reactors.example`) comes in M2.

## Development

This package lives in `packages/tgzr.orgs.modules.tasks` of the tgzr.core
monorepo. Its tests run inside tgzr.orgs.org's suite, against SQLite and
PostgreSQL. From the repository root:

```bash
uv sync --all-packages
uv run pytest packages/tgzr.orgs.org
```

The event JSON Schemas of this module are committed in
`src/tgzr/orgs/modules/tasks/schemas/events/<event type>/v<N>.json`. After
changing an event, regenerate them with `uv run tgzr.orgs.org schemas export tasks`;
`tgzr.orgs.org schemas check` fails on a missing, stale or incompatible schema.

Events are public API. See tgzr.orgs.org's `tgzr-org-module` skill
(`src/tgzr/orgs/org/agent_skills/tgzr-org-module/SKILL.md`) for the rules on changing them.

## Versioning

Every tgzr.core package has the same version, taken from the repository's git
tag (`vX.Y.Z`) through [hatch-vcs](https://github.com/ofek/hatch-vcs) (lockstep,
V3-D3); there are no per-package tags. It is written to
`src/tgzr/orgs/modules/tasks/_version.py` at build or install time (not committed),
and is also the `Module(version=...)` the org records. An org sees a changed
version as an upgrade, and `tgzr.orgs.org migrate` applies it. Releases are made
with `tools/release.py` at the repository root.

## Related packages

- [`tgzr.orgs.org`](../tgzr.orgs.org): the org, and the module authoring guide.
- [`tgzr.orgs.modules.directory`](../tgzr.orgs.modules.directory): the module this one builds on.
