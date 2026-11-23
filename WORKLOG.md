# WORKLOG: tgzr.core V3 build

Working status for whoever continues (human or agent). The binding plan is
`tgzr.pm.claude/V3/milestones.md`; handoff notes go to `tgzr.pm.claude`
(branch `implem-1`).

## Ground rules for this build (set by the project owner, 2026-11-22)

- This repository: one commit (or a few) per milestone on `main`. **Commit only after the project
  owner confirms**, and push to `origin` (`tgzr-org/tgzr.core`) only when the owner says so. History up
  to `0b4be36` is pushed.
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
| M7 Cross-org primitives | done (handoff-2026-11-23-M7); not committed until the owner confirms |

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

## Decisions (M7)

- V3-D37 (owner, 2026-11-23): a derived member is in its group only, not "every member";
  the built-in entity read queries are open to any authenticated principal (rows filtered).
- The link handshake is token-bound both ways (the target checks the requester's published
  `links.org_subject`, the requester verifies the target's `proof` token); a peer subject that
  is a member or service is refused; one established link per pair of orgs.

## Notes for whoever continues

- After a commit, run `uv sync --all-packages`: the editable installs keep the old hatch-vcs
  version and `test_installer.py` then fails on a version mismatch.
- `test_nc_live_org.py::test_environments_through_the_agent_api` can fail under a full
  concurrent run (timing); it passes alone.

## Next step

M8 (headless-and-farm.md), after the owner confirms the M7 commit. Open from M7: a module API
way to declare row-filtered queries (V3-D37, `tasks.board` refuses derived members); revocation
notices are retried while the org runs but not across a restart.
