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
| M2 API, identity, contracts | in progress |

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

## M2 progress (2026-11-23, ~03:30)

Done (not committed yet): contract (envelopes, problems, refs, CloudEvents, builtins
user_documents/services), `tools/check_contracts.py`; org API rewritten (problem+json,
`/commands` with Idempotency-Key, `/queries`, `/schemas`, access-checked `/events` with
`Tgzr-Next-After`, SSE `/events/stream`, no per-command routes, no WebSocket); services +
IdP adapter (ManualIdp) replace tokens (table/routes/CLI/admin page gone; `services` CLI,
admin Services page); Module API 2.0 (CommandRef/QueryRef binding, `on=`, result
validation); directory/tasks/community contract-first (`contract.py` + `server.py`, `[org]`
extra); remote_ui `command` action; connect `OrgSession` (+ClientCredentials, SSE client).
In flight: reactors sdk/example (helper), skills (helper). Left: members/roles/module-changes
contract handles (only user_documents and services have them), handoff.

## Next step

M2 (api.md, identity.md org side). Plan:
1. `tgzr.orgs.contract` M2 part (envelopes, problems, CommandRef/QueryRef, CloudEvents) and
   `tools/check_contracts.py` (helper, in progress at 2026-11-23 01:40).
2. Org API: problem+json, `POST /commands` with Idempotency-Key, `POST /queries`, `/schemas`,
   `/events` access-checked paging, SSE `/events/stream` (replaces ws.py), `/info` versions,
   `/modules` with schemas; drop per-command routes.
3. Module API 2 binding: `module.command(ref, aggregate=..., permission=..., on=...)`;
   directory/tasks/community and builtins contract-first (`contract.py` + `server.py`, `[org]` extra).
4. Identity: services (`org.Service.*` events), IdP adapter interface + ManualIdp, remove
   tokens (table, routes, CLI, migration 0002).
5. `tgzr.orgs.connect.OrgSession`; reactors sdk + example (client credentials, SSE, auto keys).
6. Skills: tgzr-org-module (API 2), tgzr-org-reactor, tgzr-packaging-release (contract-first).
