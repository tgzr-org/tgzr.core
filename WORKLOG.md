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
| M7 Cross-org primitives | done (commit c2ecacd, handoff-2026-11-23-M7); reduced by V3-D38 (handoff-2026-11-23-M7b) |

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

## Next step

M8 (headless-and-farm.md). Open from M7: revocation notices are retried while the org runs but
not across a restart. The admin UI has Links, Publishers and open membership (Members page).
