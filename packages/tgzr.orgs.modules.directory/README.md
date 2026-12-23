# tgzr.orgs.modules.directory

A first-party [tgzr.orgs.org](../tgzr.orgs.org) module: **the people of the organization**.

Other modules build on it. [tgzr.orgs.modules.tasks](../tgzr.orgs.modules.tasks) assigns tasks to
directory people. It never writes to the directory: it reads the directory's
events instead.

Names and emails are personal data. They are encrypted per person (the data
subject is the `Person` aggregate), and an org operator can erase them. After
erasure, the events stay in the log, and queries show `null` for name and
email.

## What it provides

Namespace `directory`, publisher `platform`, org module API `>=1,<2`.

**Aggregate** `directory.Person` (read permission `directory:read`)

| Event                              | Data                          |
|------------------------------------|-------------------------------|
| `directory.Person.Registered`      | `name`, `email` (personal), `member_id` (optional) |
| `directory.Person.Renamed`         | `name` (personal)             |
| `directory.Person.EmailChanged`    | `email` (personal)            |
| `directory.Person.Archived`        | none                          |
| `directory.Person.LinkedToMember`  | `member_id`                   |

**Commands**

| Command        | Payload           | Permission        | Notes                                     |
|----------------|-------------------|-------------------|-------------------------------------------|
| `register`     | `name`, `email`, `member_id` (optional) | `directory:write` | creates a `Person`        |
| `rename`       | `name`            | `directory:write` | rejected if the person is archived         |
| `change_email` | `email`           | `directory:write` | rejected if the person is archived         |
| `link_to_member` | `member_id`     | `directory:admin` | records which org member the person is; rejected if archived or linked to another member |
| `archive`      | none              | `directory:admin` | the person stays in the log; erasure is a separate org operation |

**Query** `people` (permission `directory:read`): `include_archived` (default
`false`). Returns `id`, `name`, `email`, `archived`, `version` and `member_id`, sorted by name.

**Reaction** `register_member` on `org.Member.Activated` (org membership, D52):
when an org member first signs in, the non-archived person with the same
email (case-insensitive) and no member yet is linked to the member
(`link_to_member`); otherwise a person is registered with the member's name,
email and `member_id`. A person already linked to the member ends it, so a
replay adds nothing.

**Projection** `directory.people` (table `directory_people`, Alembic migrations
in `src/tgzr/orgs/modules/directory/migrations/`; `0002` adds `member_id`).

## Installing it in an org

From inside an org project (created with `tgzr.orgs.org init`):

```bash
uv run tgzr.orgs.org modules install tgzr.orgs.modules.directory           # from the org's package index
uv run tgzr.orgs.org modules install <path to>/packages/tgzr.orgs.modules.directory        # local checkout (needs TGZR_ORG_ALLOW_LOCAL_MODULES=true)
uv run tgzr.orgs.org migrate
```

Every member reads the directory. To let a group edit it, an org admin grants
the module's relation on the admin UI's Access page, for example
`org:self#directory:editor@group:hr#member`.

## Using it from a client

The generated client SDK (`tgzr.orgs.client`) is not part of tgzr.core
(V3-D10). Typed module contracts and `OrgSession`, the way to call this module
from Python, arrive in milestone M2. Until then, call the org's HTTP API
(see its `/docs` page) with a token from [tgzr.orgs.connect](../tgzr.orgs.connect).

## Development

This package lives in `packages/tgzr.orgs.modules.directory` of the tgzr.core
monorepo. Its tests run inside tgzr.orgs.org's suite, against SQLite and
PostgreSQL, because they need a real org, the event store and its followers. From the repository root:

```bash
uv sync --all-packages
uv run pytest packages/tgzr.orgs.org
```

The event JSON Schemas of this module are committed in
`src/tgzr/orgs/modules/directory/schemas/events/<event type>/v<N>.json`. After
changing an event, regenerate them with `uv run tgzr.orgs.org schemas export directory`;
`tgzr.orgs.org schemas check` fails on a missing, stale or incompatible schema.

Events are public API (spec rule 3). Changes must be additive. A breaking
change needs an upcaster or a new event type, and a major version bump of this
package. See tgzr.orgs.org's `tgzr-org-module` skill (`src/tgzr/orgs/org/agent_skills/tgzr-org-module/SKILL.md`).

## Versioning

Every tgzr.core package has the same version, taken from the repository's git
tag (`vX.Y.Z`) through [hatch-vcs](https://github.com/ofek/hatch-vcs) (lockstep,
V3-D3); there are no per-package tags. It is written to
`src/tgzr/orgs/modules/directory/_version.py` at build or install time (not committed),
and is also the `Module(version=...)` the org records. An org sees a changed
version as an upgrade, and `tgzr.orgs.org migrate` applies it. Releases are made
with `tools/release.py` at the repository root.

## Related packages

- [`tgzr.orgs.org`](../tgzr.orgs.org): the org, and the module authoring guide.
- [`tgzr.orgs.modules.tasks`](../tgzr.orgs.modules.tasks): builds on this module.
