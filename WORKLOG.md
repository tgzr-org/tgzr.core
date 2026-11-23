# WORKLOG: tgzr.core V3 build

Working status for whoever continues (human or agent). The binding plan is
`tgzr.pm.claude/V3/milestones.md`; handoff notes go to `tgzr.pm.claude`
(branch `implem-1`).

## Ground rules for this build (set by the project owner, 2026-11-22)

- This repository: local git only, one commit (or a few) per milestone, never pushed.
- Handoffs: `tgzr.pm.claude`, branch `implem-1`, committed and pushed to `origin/implem-1`.
- At most two helper agents at a time besides the main one.
- Allowed local installs: `pgserver` (PostgreSQL for the postgres tests), Blender 5.3 portable, rustup.
- Strict milestone order; quality over speed.
- V2 sources (read-only): `E:\DEV_CLAUDE\_TGZR_ORG_\packages`.

## Status

| Milestone | Status |
|---|---|
| M0 Repository, CI, release | done (see handoff-2026-11-23-M0) |
| M1 Event store and log follower | done (commit 45a1014, handoff-2026-11-23-M1) |
| M2 API, identity, contracts | done (commit e5f8eeb, handoff-2026-11-23-M2) |
| M3 Entities and access | done (handoff-2026-11-23-M3); PostgreSQL run deferred to the end |
| M4 Requirements, environments, agent | done (handoff-2026-11-23-M4) |
| M5 Desktop and client API 3 | done (handoff-2026-11-23-M5); manual desktop check and PyApp exe open |
| M6 Blender | done (handoff-2026-11-23-M6); desktop clicking check and blender.yml CI run open |
| M7 Cross-org primitives | in progress |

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

## Next step

M7 (cross-org.md) is IN PROGRESS and committed as a work-in-progress snapshot ("WIP M7"): the
helper building it stopped at a usage limit before reporting. Present in the tree: links builtin
(contract builtins/links.py, org builtin/links.py, api/links.py), builtin/publisher_policy.py,
changes in access (closure/model/tuples), auth, members, org.py, settings, stream, and
tests/xorg_helpers.py. Untested as a whole: first run
`uv run --no-sync pytest -q -p no:cacheprovider -m "not postgres" packages/tgzr.orgs.org/tests`,
then finish the M7 scope (milestones.md M7, cross-org.md tests), amend into an "M7" commit.
