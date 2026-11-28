# External security review: scope and packet

The spec requires that, **before the first real organization is onboarded,
someone outside the project reviews the authentication, authorization and
module-loading code.** That review has **not happened yet**; this page is the
packet for the reviewer. Record the outcome at the end.

## System in one paragraph

An organization runs its own org. The desktop client signs in once to the organization's identity provider (OIDC, PKCE, loopback redirect) and every app it runs calls the org with that shared bearer access token. The org is a resource server only; it never handles passwords. Modules are Python packages loaded in-process, and the organization decides which publishers it trusts. Data lives in an append-only event log in the org's database. Personal data fields are encrypted per person, so a person can be erased by destroying their key.

## In scope

| Area | Code | What to look for |
| --- | --- | --- |
| Token validation | `src/tgzr/orgs/org/auth.py` (`Authenticator`, `JWKSCache`) | algorithm confusion; `kid` handling; JWKS fetch (SSRF, refresh storms); required claims; leeway; issuer discovery; UserInfo email claims (`sub` binding, cache, fail-closed) |
| Membership (D52) | `src/tgzr/orgs/org/members.py` (`Membership`, `MemberBook`), `builtin/members.py`, `cli.py members` | first sign-in claims an invitation only with `email_verified`; binding (issuer, subject) once, races included; a bound member never matched by email again; suspended/removed members refused on HTTP and in subscriptions; `activate` only by the org; the role cap on invite and set_roles; self-suspension; the bootstrap admin only while no member was ever invited |
| Principal and policy | `auth.py` (`Principal.allows`, `_grants`), `bus.py` (`CommandBus.execute`, `QueryBus.run`) | wildcard matching; permissions from roles only (no per-app cap, D37); any path to a handler that skips `require()` |
| HTTP surface | `src/tgzr/orgs/org/api/app.py`, `api/middleware.py` | dynamically generated routes; error mapping that leaks data; body-size and rate-limit bypass; CORS |
| Org API tokens (D40) | `src/tgzr/orgs/org/tokens.py`, `auth.py` (`authenticate`, `tgzr_` prefix), `/admin/tokens` routes, `cli.py tokens`, the admin UI Tokens page | secret entropy and SHA-256 at rest; constant-time compare and a uniform 401 (no id/status oracle); revocation and expiry on HTTP and in live subscriptions (re-checked every 30 s); the grant cap (only roles within the caller's permissions) and the no-tokens-from-tokens rule; plaintext never logged or listed |
| Realtime | `src/tgzr/orgs/org/api/ws.py` | per-event permission filter; token expiry during long streams; resource exhaustion |
| Module loading and trust | `src/tgzr/orgs/org/modules/loader.py`, `installer.py`, `cli.py` (`modules ...`) | allowlist and provenance check (`uv.lock` sources); subprocess invocation; rollback paths |
| Module isolation | `src/tgzr/orgs/org/modules/context.py`, `bus.py` (`_check_owned`) | ownership enforcement (rule 1); context scoping (rule 2). In-process bypass is an **accepted risk**, see below |
| Crypto-shredding | `src/tgzr/orgs/org/crypto.py`, `eventstore/es_adapter.py` (`FieldCryptoMapper`), `org.py` (`erase_subject`, `_purge_deleted_storage`) | AES-GCM usage (nonces, AAD); key wrapping; plaintext remnants; refusal of new data after erasure |
| Blobs | `src/tgzr/orgs/org/blobs.py`, `/blobs` routes | path traversal; size limits; content-type handling |
| Configuration and secrets | `src/tgzr/orgs/org/settings.py`, `cli.py init` | secret file permissions; precedence; secrets in logs |
| Client helpers | `tgzr.orgs.connect` repo (`src/tgzr/orgs/connect`) | PKCE, `state` check, loopback receiver, token storage |
| Admin UI (optional, D38) | `src/tgzr/orgs/org/ui/admin.py` | OIDC callback (`state`, PKCE, redirect URI from `PUBLIC_URL` or the request's Host); server-side session storage (`ADMIN_UI_STORAGE_DIR`, cookie signed with `admin_ui_storage_secret`); token re-validation per page; permission checks (`org:events:read`); no Content-Security-Policy set; rate-limit exemption for `/adminui/_nicegui*` |

## Accepted risks (documented, by decision)

1. **Modules run in-process** (D10) and can bypass the context object, read the master key, or use the database directly. Trust in the publisher is the control (allowlist plus pinned lockfile plus index per publisher). Keep the module interface narrow, so that modules can move out of process later.
2. **Backups contain wrapped keys**: data erased after a backup survives in that backup until it expires (the retention policy in `docs/deployment.md`).
3. **The rate limiter is in-memory**, per process.
4. **The publisher field is self-declared**; provenance (`uv.lock` registry source must equal the publisher's configured index) is what binds it. Signed attestations are a later evaluation.
5. **API tokens never expire unless the operator sets `--expires-in`**, and a revoked token can keep an open subscription for up to 30 s. A leaked token is valid until it is revoked; it can do only what its roles grant, and cannot create tokens.

## Existing evidence

- `tests/test_auth.py`: for every command and query, a token with no permission, the wrong issuer, the wrong audience, an expired token or a not-yet-valid token is refused. Also covers forged, `none` and HMAC tokens, key rotation, and the unknown-`kid` fetch limit.
- `tests/test_api_tokens.py`: bad, unknown, revoked and expired tokens all get the same 401; roles are resolved per request; the grant cap; no tokens from tokens; a subscription closes after a revoke; the CLI and admin API.
- `tests/test_modules.py`: ownership refusals, allowlist, provenance, API compatibility.
- `tests/test_erasure.py`: encryption at rest; erased data absent from projections, queries, replays, subscriptions, aggregates and the raw SQLite file.
- `tgzr.tools.devops ci audit` runs `pip-audit` on the locked set and fails on any known vulnerability (run before a release, V3-D46).

## Outcome

| Date | Reviewer | Findings | Status |
| --- | --- | --- | --- |
| *pending* | | | **Required before onboarding the first organization** |
