# Deploying a tgzr org

This guide is for an organization's tech team. An org is one Python service with
one database. It holds your organization's data, runs the modules you trust, and
serves your desktop apps.

## 1. Requirements

- Linux host (or any OS with Docker); 1 vCPU and 1 GB RAM are plenty for a small team.
- A reverse proxy that terminates TLS (Caddy, nginx, Traefik). **TLS is required.** The org itself only speaks plain HTTP on `127.0.0.1:8080`.
- A database:
  - **SQLite** (default): nothing to install; one file in `data/`.
  - **PostgreSQL 14+**: for larger teams. Use the same code, chosen by configuration.
- An OIDC identity provider. The platform's provider is the default; you can point the org at your own (see §5).
- With Docker: Docker 24+. Without Docker: Python 3.12+ and [uv](https://docs.astral.sh/uv/).

## 2. Install

### With Docker (recommended)

**The published image.** Every release has a public image,
`ghcr.io/tgzr-org/tgzr-org:<version>` (and `:latest`), built from `deploy/Dockerfile`
by the `image` workflow:

```sh
docker volume create acme-org
docker run -d --name acme-org --restart unless-stopped \
  -p 127.0.0.1:8080:8080 -v acme-org:/org \
  -e TGZR_ORG_NAME="Acme" -e TGZR_ORG_INIT_ARGS="--admin-ui" ghcr.io/tgzr-org/tgzr-org:0.401
```

**Building it yourself.** `deploy/Dockerfile` installs a released `tgzr.orgs.org` from
the package index `https://pi.public.tgzr.net/tgzr/beta`, which serves the tgzr packages
and all their dependencies (`tgzr/beta` inherits the curated `pypi/allowed`; nothing
comes from PyPI). Build it with `deploy/` as the context. Build arguments:
- `TGZR_ORG_VERSION`: the version to install. Empty (the default) means the latest on the index.
- `TGZR_ORG_INDEX`: another index.

The org project the image creates uses that index as its only index, and is
pinned to the image's version (`init --org-index … --org-version …`).

From a tgzr.core checkout, `tgzr.tools.devops image build --version 0.401` does this build
with the release's tags and labels (`--latest`, `--push` to publish to ghcr.io after
`docker login ghcr.io`), and `tgzr.tools.devops image smoke --image <name> --module-from-index`
checks an image: init, a module install, migrate, run and `/health` in a fresh volume.
By hand:

```sh
docker build -t tgzr.orgs.org --build-arg TGZR_ORG_VERSION=0.401 deploy/
docker volume create acme-org
docker run -d --name acme-org --restart unless-stopped \
  -p 127.0.0.1:8080:8080 -v acme-org:/org \
  -e TGZR_ORG_NAME="Acme" -e TGZR_ORG_INIT_ARGS="--admin-ui" tgzr.orgs.org
```

**First start.** When `/org` has no org project and `TGZR_ORG_NAME` is set, the
container creates it (`init --organization "$TGZR_ORG_NAME" $TGZR_ORG_INIT_ARGS`)
and runs `migrate`, then starts the org. Without `TGZR_ORG_NAME` it exits with a
message. You can also create the project yourself first:
`docker run --rm -it -v acme-org:/org tgzr.orgs.org init --organization "Acme"`,
then `docker run --rm -v acme-org:/org tgzr.orgs.org migrate`.

**Every start** runs `uv sync` against the project's lockfile. When the image's
`tgzr.orgs.org` version differs from the project's pin, the container first
re-pins it, re-locks the org's own packages (`uv lock --upgrade-package`) and
runs `migrate` (see §8).

The `/org` volume holds everything that must persist:
- `pyproject.toml` and `uv.lock`: the org's environment, with every module pinned.
- `.env`: settings.
- `secrets/`: the master key, and any database password.
- `data/`: the SQLite database.
- `backups/`.

Run every `tgzr.orgs.org` command the same way, for example `docker run --rm -v acme-org:/org tgzr.orgs.org modules list`.

**Unreleased code.** `tgzr.tools.devops image build --local` (from a tgzr.core checkout)
builds wheels of `tgzr.orgs.org` and of every workspace package it needs into
`deploy/build/docker-wheels`, then an image (`tgzr.orgs.org:dev` by default) from
`deploy/docker/Dockerfile.wheels` that installs them. Its org projects are pinned to
those wheels (`init --wheels-dir /opt/wheels`); modules come from an index or a mounted
wheel. `tgzr.tools.devops image smoke` checks it (it installs a module from a wheel built
from the checkout). First start and upgrades work the same way.

### On CapRover

Deploy the published image: nothing is built on the CapRover server.

1. **Create the app.** Tick **Has Persistent Data**.
2. **App Configs.**
   - **Persistent directories:** map the path in the app `/org` to a label, for example `acme-org`. CapRover creates the volume `captain--acme-org`.
   - **Container HTTP port:** `8080`.
   - **Environment variables:**
     - `TGZR_ORG_NAME=Acme`: creates the org on the first start.
     - `TGZR_ORG_PUBLIC_URL=https://<app domain>`.
     - `TGZR_ORG_ADMIN_EMAIL=you@example.com`: invited as the first admin (§5). Without it, nobody can sign in.
     - The OIDC settings (§4, §5): `TGZR_ORG_OIDC_ISSUER`, `TGZR_ORG_OIDC_AUDIENCE`, `TGZR_ORG_OIDC_CLIENT_ID`…
     - For the admin UI: `TGZR_ORG_INIT_ARGS=--admin-ui` (read only on the first start; `init` then writes `TGZR_ORG_ADMIN_UI=true`).
     - To link this org with other orgs (cross-org.md): its own identity, `TGZR_ORG_ORG_CLIENT_ID=<client id>` (a confidential client with client credentials at the same issuer), and the secret in `/org/secrets/org_client_secret`. The issuer must support resource indicators (RFC 8707): allow the client to request each linked org's `OIDC_AUDIENCE` as `resource`, and put the client id in the tokens' `sub`.
3. **HTTP Settings.** Enable HTTPS (and **Force HTTPS**) and **Websocket Support**: the realtime API and the admin UI use WebSockets.
4. **Deploy** the image of the version you want:

   ```sh
   caprover deploy -i ghcr.io/tgzr-org/tgzr-org:0.401      # asks for the server and the app, or use -u/-a/-p
   ```

   Or, in the app's **Deployment** tab, "Deploy via ImageName" with the same name. The first start installs the org's environment into the volume before it answers, so it takes a minute or two.

Notes:
- **Pin a version.** Deploy `:<version>`, not `:latest`, so an org changes version only when you deploy another tag.
- **Upgrading.** Deploy the next version's image. The container upgrades the org on start (§8). Take a backup first.
- **V2 orgs are not upgraded to V3.** V3 orgs start fresh (V3-D2): deploy V3 as a new app, or on a new persistent directory. Never deploy a V3 image (0.3xx, 0.4xx) on a V2 org's volume.
- **Settings.** `TGZR_ORG_*` variables override the project's `.env`. Prefer setting them in CapRover over editing `/org/.env`.
- **Commands** (modules, backups, members): use the admin UI, or on the host run `docker exec -it $(docker ps -q -f name=srv-captain--<app>) tgzr-org-entrypoint modules list` (any `tgzr.orgs.org` command).
- **Backups.** Back up the `captain--<label>` volume, and run `tgzr.orgs.org backup` on a schedule (§7).
- **Run one instance.** Keep the app's instance count at 1, as with any SQLite org and the admin UI.

### Without Docker

`tgzr.orgs.org` and its dependencies are published to the package index
`https://pi.public.tgzr.net/tgzr/beta`. `init --org-index <URL>` makes it the
project's only index, and `--org-version` pins `tgzr.orgs.org`. Alternatives:
`init --wheels-dir <folder>` with wheels of the org's four packages
(`uv build --wheel` in each checkout), or, for development,
`init --editable-packages-dir <folder of checkouts>`.

`init` writes the org project's `pyproject.toml`: a deployment folder, not a
package. It depends on `tgzr.orgs.org` (`tgzr.orgs.org[admin-ui]` with `--admin-ui`, `[s3]` with `--s3`; the Docker image always passes `--s3`)
and `tgzr.orgs.connect`; add modules with `tgzr.orgs.org modules install`.

```sh
uvx --index-url https://pi.public.tgzr.net/tgzr/beta tgzr.orgs.org init /srv/acme-org \
  --organization "Acme" --org-index https://pi.public.tgzr.net/tgzr/beta --org-version 0.401
cd /srv/acme-org
uv run tgzr.orgs.org migrate
uv run tgzr.orgs.org run            # put it under systemd, see below
```

A systemd unit:

```ini
[Unit]
Description=tgzr org
After=network-online.target

[Service]
User=tgzr
WorkingDirectory=/srv/acme-org
ExecStart=/usr/local/bin/uv run --no-sync tgzr.orgs.org run
Restart=on-failure
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=/srv/acme-org

[Install]
WantedBy=multi-user.target
```

## 3. Reverse proxy and TLS

Caddy:

```
org.acme.example {
    reverse_proxy 127.0.0.1:8080
}
```

nginx (WebSockets are needed for `/subscribe`):

```nginx
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto https;
    client_max_body_size 5m;   # match max_blob_bytes if you enable blobs
}
```

Give your users the public URL (`https://org.acme.example`). They enter it in the desktop client.

## 4. Configuration

Settings come from these sources:
- `.env` in the org directory;
- `TGZR_ORG_*` environment variables, which override `.env`;
- one file per secret in `secrets/` (e.g. `secrets/master_key`, `secrets/pg_password`). A `TGZR_ORG_<NAME>` variable overrides the file.

Secrets never go in the database or the logs.

| Setting | Default | Meaning |
| --- | --- | --- |
| `NAME` | `organization` | Shown in `/info` |
| `DB_BACKEND` | `sqlite` | `sqlite` or `postgres` |
| `SQLITE_PATH` | `data/org.sqlite` | |
| `PG_HOST`, `PG_PORT`, `PG_USER`, `PG_DBNAME`, `PG_SCHEMA` | | `PG_PASSWORD` goes in `secrets/pg_password` |
| `OIDC_ISSUER` | `https://id.public.tgzr.net/auth/v1/` (the platform's) | The ONE issuer this org trusts, exactly as its discovery document writes it (a trailing slash counts) |
| `OIDC_AUDIENCE` | `tgzr.orgs.org` | Must be the `aud` of access tokens |
| `OIDC_JWKS_URL` | discovered | Override JWKS discovery |
| `OIDC_CLIENT_ID` | `tgzr.edge.home` | Public client the desktop client signs in with (PKCE), once for all its apps |
| `ADMIN_EMAIL` | none | Invited as `admin` at start while the org has no members (§5). `init --admin-email` writes it |
| `OIDC_USERINFO_URL` | discovered | Override the UserInfo endpoint (asked for the email claims when the access token lacks them) |
| `MEMBER_PROFILE_REFRESH_SECONDS` | `3600` | How often (at most, per member) a member's name and verified email are re-read from the provider at sign-in and stored when they changed (§5); `0` turns it off |
| `USERINFO_CACHE_SECONDS` | `300` | UserInfo answers are cached per token for this long (never past its expiry) |
| `ACCESS_SEED` | `["org:self#member@*", "org:self#admin@group:admins#member"]` | JSON list of relation tuples the org writes **once each** at start (V3-D84). A tuple ever written is never written again, even after a revoke. A tuple naming a relation of a module not installed yet waits (logged) until a start where the module is installed. Tuples only: permission bindings are the modules' defaults plus admin overrides |
| `TRUSTED_PUBLISHERS` | `{"platform": <platform index>}` | JSON: publisher → package index URL, or a list of them (the first is the main one) |
| `ALLOW_LOCAL_MODULES` | `false` | Development only: accept modules from local paths, whose publisher cannot be verified (D22). `init --editable-packages-dir` turns it on |
| `MODULE_CONFIG` | `{}` | JSON: namespace → module settings |
| `MASTER_KEY` | (secret) | 32 bytes, base64. Generated by `init`. **Back it up separately** |
| `CORS_ORIGINS` | `[]` (off) | Only for browser-based apps |
| `MAX_REQUEST_BYTES` | `1048576` | Larger requests get 413 |
| `RATE_LIMIT_PER_MINUTE` | `600` | Per bearer token, and 4x that per client address (both apply); 0 disables |
| `READ_YOUR_WRITES_TIMEOUT` | `2.0` | Seconds a query waits for `min_position` before answering 503 |
| `BLOB_STORE` | `none` | `local` (on disk) or `s3` (an S3-compatible bucket, below) enables `/blobs` (content-addressed files). With `none`, `/blobs` answers 404 "this org does not store files", and modules turn off the features that keep files (image attachments, for example) |
| `BLOB_DIR`, `MAX_BLOB_BYTES` | `data/blobs`, 5 MB | With `s3`, `BLOB_DIR` holds only uploads in progress (`tmp/`) |
| `BLOB_S3_BUCKET`, `BLOB_S3_ACCESS_KEY_ID` | none | `s3`: the bucket and the key id. The secret key goes in `secrets/blob_s3_secret_access_key`. Needs the `tgzr.orgs.org[s3]` extra |
| `BLOB_S3_ENDPOINT_URL`, `BLOB_S3_REGION`, `BLOB_S3_KEY_PREFIX` | AWS, the service's default, none | `s3`: any S3-compatible service (MinIO, Ceph, Wasabi...); the prefix puts the blobs under `<prefix>/` in a shared bucket |
| `USER_DOCUMENT_MAX_BYTES` | 64 KiB | The largest user document (D62): what one edge app keeps under one name for one member (its settings, the client's theme) |
| `PG_DUMP_COMMAND`, `PG_RESTORE_COMMAND` | `["pg_dump"]`, `["pg_restore"]` | Must not be older than the server |

### Blobs in an S3 bucket (V3-D47)

1. Install the extra. Orgs created by the Docker image already have it. Otherwise create the project with `tgzr.orgs.org init --s3`, or in an existing project's `pyproject.toml` change `"tgzr.orgs.org"` to `"tgzr.orgs.org[s3]"` (with the admin UI: `"tgzr.orgs.org[admin-ui,s3]"`), then run `uv sync`. For a Docker org created before 0.342, make that change in the `/org` volume and restart the container.
2. Create the bucket, and keys allowed to `s3:ListBucket` on it and `s3:GetObject`, `s3:PutObject` and `s3:DeleteObject` on its objects (under the prefix, when you set one).
3. Set `BLOB_STORE=s3`, `BLOB_S3_BUCKET`, `BLOB_S3_ACCESS_KEY_ID` (and `BLOB_S3_ENDPOINT_URL`, `BLOB_S3_REGION`, `BLOB_S3_KEY_PREFIX` as needed), and put the secret key in `secrets/blob_s3_secret_access_key`. A `.env` written by `init` (0.342 or newer) lists them all, commented, in a section per backend: uncomment the ones you need (`--s3` installs only the extra, the lines stay commented).
4. Restart the org. It refuses to start, saying why, when the extra is missing, a setting or the secret is missing, or the bucket cannot be reached with these keys.

The **Blobs** page (admin UI, and the desktop's Manage app; `org:blobs:read`) shows the store's settings, whether it can be reached now, and every blob link: which module purpose and object each blob is used for, its size and type. It is read-only, and does not list objects that no link refers to.

Blobs already stored on disk are not moved: copy them into the bucket first (each `BLOB_DIR/<aa>/<bb>/<sha256>` file to the key `<prefix>/<aa>/<bb>/<sha256>`, with its content type from the `.json` next to it). While the bucket cannot be reached, `/blobs` answers 503.

## 5. Identity and permissions

The org never sees passwords. It accepts access tokens from one OIDC issuer. Each token's signature is checked against the issuer's published keys, along with its `iss`, `aud`, `exp` and `nbf` claims. A user is identified by (issuer, subject), never by email address.

1. In your identity provider, register:
   - a **public** client for desktop apps (authorization code + PKCE, loopback redirect `http://127.0.0.1/*`);
   - an API audience matching `OIDC_AUDIENCE`.
2. Make sure access tokens (or, failing that, the provider's UserInfo endpoint) carry the user's `email`, `email_verified` and `name`. Most providers release them with the `email` and `profile` scopes; clients always request `openid offline_access email profile` (fixed, not a setting). The org only trusts an email the provider marks as verified.
3. **Members** (D52). Only members of the org can use it. Org admins (and holders of `org:self#org:members_manager`) invite people by email, optionally into groups, on the admin UI's **Members** page, through the `org` module's commands (`/aggregates/org.Member/...`, permission `org:members:admin`), or on the host:

   ```sh
   tgzr.orgs.org members invite ada@acme.example --group compositors
   tgzr.orgs.org members list
   tgzr.orgs.org members suspend <member id>       # reactivate, remove
   ```

   The invited person's first sign-in with that email, verified by the provider, activates the membership, binds it to their (issuer, subject) and writes the invitation's group memberships (`group:compositors#member@user:<issuer>|<subject>`). From then on the email is never used to recognize them: a member who changes their email at the provider stays a member, and another account showing that email gets nothing. The member's name and email are kept in step with the provider: at most once an hour per member (`MEMBER_PROFILE_REFRESH_SECONDS`), a sign-in re-reads them and stores any change. A new email is stored only when the provider marks it verified and no other member holds it; otherwise the old one stays. This never blocks a sign-in. Anyone else gets **403** with the reason (not a member, email not verified, membership suspended), and open subscriptions close within 30 s (code 4403). A removed member can be invited again. A group needs no creating: invite someone into a new name (type it in the page's Groups field and press Enter) and the group exists once they sign in. You can only invite into groups whose memberships you may grant (`access:admin` on the group), only an org admin acts on an org admin's membership, and you cannot suspend or remove yourself. The directory module, when installed, links each new member to the person with the same email, or registers them.

   **The first admin:** set `TGZR_ORG_ADMIN_EMAIL` (or `init --admin-email`). At start, while no one was ever invited, the org invites that email into the group `admins`, which the default access seed makes org admins. **Recovery:** the `members` commands act as the org itself, so whoever can run commands on the host can always fix memberships.

   Groups from the identity provider are ignored: groups live in the org.
4. **Access: groups and relations** (V3-D84). There are no roles. Every grant is a relation tuple, `object#relation@subject`, recorded in the event log:
   - **Org membership** is `org:self#member`. The default seed gives it to every active member (`org:self#member@*`). To limit it to a group, revoke `*` and grant the group instead, or set the seed before the first start:

     ```sh
     TGZR_ORG_ACCESS_SEED='["org:self#member@group:staff#member", "org:self#admin@group:admins#member"]'
     ```
   - **Org admins** hold `org:self#admin`: every permission on every object. The default seed grants it to the group `admins`.
   - **Org-level permissions** come through relations on `org:self`: the built-in `admin`, `member`, `reactor` and `reactor_host`, and the relations modules declare, named `<module>:<name>` (`org:self#storage:manager@group:td#member` lets the group `td` manage storages; `org:self#directory:editor@...` edits the directory; `org:self#org:members_manager@...` manages members). A module may also give one of its org relations rights on every object of its own types: storage managers see and grant who uses each storage, and secret managers who reveals each secret.
   - **Entity access** is granted on entities and flows down the tree. Root entities are containers ("Projects", "Forums"...): to grant several items at once, put them under one entity and grant on it.
   - **Review:** the admin UI's **Access** page lists every org relation (title, module, what it grants, holders; grant and revoke) and, per permission, the relations granting it on `org` and on `entity`. The desktop's Manage app shows both read-only, the `access.org_relations` and `access.permissions` queries return them, and `tgzr.orgs.org access relations` / `access permissions` print them on the host. Tuples of a module that is no longer installed show as "relation not installed" and grant nothing. Admins can rebind any permission (`access.Binding.Set`).
5. Permissions are `<module>:<action>`. Each command and query documents the permission it needs in the OpenAPI document at `/docs`. Org-level permissions (org admins; some are bound to module relations):
   - `org:events:read`: the raw log, and all events in subscriptions;
   - `org:subjects:erase`;
   - `org:blobs:read`: download any blob, and see the blob store and its links (the **Blobs** page of the admin UI and of the desktop's Manage app);
   - `org:blobs:write`: upload a blob without a purpose;
   - `org:members:read` and `org:members:admin`: list and manage org members (D52; also `org:members_manager`);
   - `org:services:read` and `org:services:admin`: services (V3-D12);
   - `org:modules:admin`: install, upgrade and uninstall modules from the admin UI or the API (D47).
6. What a user can do is decided by relations only (`Org.decide`). The desktop client signs in once and shares its token with every app, so the org does not tell apps apart and does not read the token's `scope` claim for authorization.

### Registering the desktop client

| Parameter | Value |
| --- | --- |
| Client type | **Public** (no secret); token endpoint auth method `none` |
| Grant types | `authorization_code`, `refresh_token` |
| PKCE | Required, `S256` |
| Redirect URI | `http://127.0.0.1:<any port>/callback`: a random free port per sign-in (RFC 8252). If your provider needs an exact URI, register one port and pass it with `login --port` (and `OrgConnection.login(redirect_port=...)`) |
| Client ID | Set `TGZR_ORG_OIDC_CLIENT_ID` to it (published in `/info`) |
| Scopes | Clients request exactly `openid`, `offline_access`, `email`, `profile` (fixed). No permission scopes are needed |
| Access tokens | **JWT**, asymmetrically signed, with `aud` = `OIDC_AUDIENCE`, `sub`, `exp`, and ideally `email`, `email_verified` and `name` (otherwise the org reads them from UserInfo, at the first sign-in only) |

### Testing your setup

```sh
tgzr.orgs.org login                 # browser sign-in like a desktop app, then explains the token
TOKEN=$(tgzr.orgs.org login)        # the access token alone goes to stdout
tgzr.orgs.org check-token "$TOKEN"  # explain any token: claims, accepted or why not, membership, groups, relations, permissions
curl -H "Authorization: Bearer $TOKEN" https://org.acme.example/queries/directory/people
```

`login` runs the redirect listener on `127.0.0.1` of the machine it runs on. Inside a container, the host's browser cannot reach it: run `login` from a source checkout on your workstation (same `.env` values), and use `check-token` in the container.

**Leaving the platform:** point `OIDC_ISSUER` at your own provider. Users are keyed by (issuer, subject), so accounts are never silently merged: the org's current members are refused under the new issuer, admins included, until they are removed and invited again (`tgzr.orgs.org members remove <id>`, then `members invite <email>`), and what was granted to them directly must be granted again. Migrating users' history to new subjects is your responsibility (no DIDs, by design).

### Services for headless processes

A process that runs without a person at the keyboard (a reactor, which reacts to module events from outside the org like a module reaction does inside it; a script; CI) cannot use the browser sign-in. Register it as a **service** (V3-D12, V3-D55): the org issues its credential, and the service holds relations like a user.

1. On the org host (or the admin UI's **Services** page):

   ```sh
   tgzr.orgs.org services create onboarding-reactor
   ```

   The client id and secret are printed once: store them in the process's secret store or `.env` (`TGZR_REACTOR_CLIENT_ID`, `TGZR_REACTOR_CLIENT_SECRET`). The process exchanges them at `POST /services/token` (client credentials) for short-lived org-signed tokens.
2. Grant it what it needs, as relations on `service:<client id>`: `org:self#reactor@service:<client id>` for a reactor, an entity relation for the entities it works on (`entity:<id>#editor@service:<client id>`), a module relation (`org:self#storage:manager@service:<client id>`).
3. `tgzr.orgs.org services rotate <id>` issues a new secret (the old one stops at once); `services remove <id>` refuses its tokens from then on.

### Admin UI

The org can serve a small browser admin UI at `/adminui` (D38). It has an Overview page (version, modules, auth settings, log position, projection and reaction status), an Events page (the log, paged, for users with `org:events:read`), an Access page (the org relations and permissions, tuples on any object, binding overrides; `access:admin`, V3-D84), a Services page (`org:services:admin`), a Members page (invite into groups, suspend, remove, the join policy; `org:members:admin`, D52) and a Modules page (details, updates, install, upgrade and uninstall, for users with `org:modules:admin`, D47; see Modules). It is off by default.

1. Install the extra: create the project with `tgzr.orgs.org init --admin-ui`, or in an existing project's `pyproject.toml` change `"tgzr.orgs.org"` to `"tgzr.orgs.org[admin-ui]"`, then run `uv sync`.
2. Set `TGZR_ORG_ADMIN_UI=true`. `init` writes `secrets/admin_ui_storage_secret`, which signs the session cookie. Older projects need that file created: any long random string, mode 0600.
3. At your provider, add `https://<org>/adminui/callback` to the redirect URIs of the desktop client (`OIDC_CLIENT_ID`). To use a different client, set `TGZR_ORG_ADMIN_OIDC_CLIENT_ID`; it must be a public client with PKCE.
4. Behind a reverse proxy, set `TGZR_ORG_PUBLIC_URL=https://<org>` so the redirect URI is right. Your proxy must also forward WebSockets for `/adminui/_nicegui_ws/`.

Signing in uses the authorization code flow with PKCE. Tokens stay on the server in `ADMIN_UI_STORAGE_DIR` (default `data/admin-ui`) and never reach the browser. Every page re-validates the token with the same checks as the API, and a user needs an active membership to see anything (each page then needs its permission); a refused sign-in shows the reason. The UI keeps state in the process, so run a single worker, as `tgzr.orgs.org run` does.

## 6. Modules

```sh
tgzr.orgs.org modules list
tgzr.orgs.org modules install tgzr.orgs.modules.tasks            # resolves from your configured indexes
tgzr.orgs.org modules install tgzr.orgs.modules.messages tgzr.orgs.modules.talky   # together: one backup, all or nothing
tgzr.orgs.org modules install --upgrade tgzr.orgs.modules.tasks
tgzr.orgs.org modules uninstall tasks               # drops its tables; its events stay in the log
```

An install or upgrade runs these steps:
1. Back up the database.
2. Resolve the **whole** set of modules together with uv. A conflict fails the operation and changes nothing.
3. Check every module in a fresh process: its publisher is on your allowlist, its package came from that publisher's index (as recorded in `uv.lock`), and it supports this org's module API.
4. Run migrations, and rebuild the projections the module marks as affected.

If any step fails, `pyproject.toml` and `uv.lock` are restored. **Downgrades are not supported: restore the backup instead.**

### From the admin UI or the API

The admin UI's **Modules** page (permission `org:modules:admin`) lists the installed modules with their details, checks each module's index for a newer version, and installs (one or several requirements, separated by spaces or commas, with one backup and one restart), upgrades and uninstalls modules. The same request is `POST /aggregates/org.ModuleChange/commands/request` with `{"op": "install", "requirement": "…"}`, `{"op": "upgrade", "namespace": "…", "version": "…"}` or `{"op": "uninstall", "namespace": "…"}`. `GET /admin/modules/changes` shows the pending change and the latest results, and `GET /admin/modules/updates` shows the available updates.

A running org cannot change its own modules, so `tgzr.orgs.org run` runs the org under a small **supervisor** process. When a change is requested, the org writes it to `.tgzr/module-op.json` in the project and signals the supervisor. The supervisor then:
1. Stops the org. **The org is unavailable** until step 3.
2. Runs the same steps as `modules install`/`uninstall` above, including the backup and the rollback.
3. Writes the result to `.tgzr/module-ops.jsonl` and starts the org again, whether the change succeeded or was rolled back.

The admin UI reconnects when the org is back and shows the result. Every request and its outcome are in the event log (`org.ModuleChange`), with who asked. One change runs at a time. The admin UI cannot uninstall built-in modules, or a module another module requires. It can install a local path only with `allow_local_modules`, and an index only if it is a trusted publisher's.

The supervisor forwards `SIGTERM`/`SIGINT` to the org and exits like it, so Docker, systemd and Ctrl-C work as before. `tgzr.orgs.org run --no-supervisor` serves in a single process: module changes then need the CLI.

**Windows: development only.** Windows has no `SIGUSR1`, so there the supervisor watches for the request file instead. It stops the org with Ctrl-Break, which the org handles as a graceful shutdown. This is implemented for development orgs but is not production ready, and `run` prints a warning saying so. Run production orgs on Linux (Docker or systemd).

**Trust.** Modules run inside the org process with full access. The allowlist and the pinned lockfile are the only controls; there is no sandbox. Only add publishers you would give database access to. Platform modules come from the `platform` publisher. To trust another publisher, add it with its package index:

```sh
TGZR_ORG_TRUSTED_PUBLISHERS='{"platform": "https://pi.public.tgzr.net/tgzr/beta", "acme-dev": "https://pkgs.acme.example/simple"}'
```

The default trusts only `platform` modules from `https://pi.public.tgzr.net/tgzr/beta`.

**An org installing from its own index** (`init --org-index`, the image's `TGZR_ORG_INDEX`), for example a studio index that inherits the platform's on devpi, resolves platform modules through that index too. Two ways to keep them trusted:

- **Pin them to the platform's index (recommended):** `modules install` pins every module to its publisher's main index when uv resolved it from another one, and `tgzr.orgs.org modules pin` does it for the modules already installed (an org upgraded from before 0.330). The admin UI's **Modules** page shows the index each module is locked from, warns about those not locked from their publisher's main index, and its **Pin to the main indexes** button does the same as `modules pin` (the org restarts, as for an install). The pins are `[tool.uv.sources]` entries in the org's `pyproject.toml`, so they survive upgrades: keep that file on a volume.

  To go back from a list to the main index alone: while the list is set, pin (the admin UI or `modules pin`; a module locked from the other index is pinned even though the list allows it), then set the publisher to its main index alone and restart.
- **Or list both indexes for the publisher:** a publisher takes a list, its main index first:

```sh
TGZR_ORG_TRUSTED_PUBLISHERS='{"platform": ["https://pi.public.tgzr.net/tgzr/beta", "https://pi.example/studio/beta"], "studio": "https://pi.example/studio/beta"}'
```

Anyone who can upload to the second index can then publish a `platform` module there: list it only when you control it.

`TGZR_ORG_TRUSTED_PUBLISHERS` is the org server's own setting. The admin UI's **Publishers** page is another one: which indexes the desktops this org manages may install from (V3-D26), saved in the org.

## 7. Backups and restore

```sh
tgzr.orgs.org backup                        # -> backups/org-<timestamp>.sqlite | .pgdump
```

- **SQLite** uses the online backup API, so it is safe while the org runs.
  - To restore: stop the org, then copy the file over `data/org.sqlite` (or use `tgzr.orgs.org.backup.restore_sqlite`), and start the org.
- **PostgreSQL** uses `pg_dump --format=custom` of the org's schema. `pg_dump` must be at least the server's major version; set `PG_DUMP_COMMAND` otherwise.
  - To restore: stop the org, then run `pg_restore --clean --if-exists -d <db> <file>` (or `tgzr.orgs.org.backup.restore_postgres`), and start the org.
- Copy backups off the host. Schedule `tgzr.orgs.org backup` (cron/systemd timer) at least daily, and test a restore regularly.
- **Blobs in S3 (`BLOB_STORE=s3`) are not in the backup:** turn on the bucket's versioning, or back it up with the service's own tools. Local blobs (`BLOB_STORE=local`) are files under `BLOB_DIR`: back that folder up with `data/`.
- **Back up `secrets/master_key` separately, and protect it.** Without it, personal data in the log and in backups cannot be decrypted. With it plus a backup, data erased *after* that backup can be recovered: see below.

### Erasure and retention

Personal data in events is encrypted with a per-person key. Erasure (`tgzr.orgs.org subjects erase <id>`, or `POST /admin/subjects/{id}/erase`) does the following:
- deletes that key;
- rebuilds every projection that may hold personal data;
- purges deleted rows from the database files (SQLite secure delete and a WAL checkpoint; PostgreSQL `VACUUM FULL` of the affected tables).

The person's data then appears in no query, subscription or replay.

**Backups taken before an erasure still contain the person's key.** Set a backup retention period (for example 30 days) and state it in your privacy notice: erased data disappears from backups once the last backup older than the erasure has expired. On PostgreSQL, the same applies to WAL archives and replicas. Blobs (`/blobs`) are not crypto-shredded; modules must not store personal data in them.

## 8. Upgrading the org

- **Docker and CapRover:** build or pull the new image and restart the container. When the image's `tgzr.orgs.org` version differs from the project's pin, the entrypoint runs `tgzr.orgs.org pin-org-version /org <version>`, then `uv lock --upgrade-package` for `tgzr.orgs.org`, `tgzr.orgs.connect`, `tgzr.libs.nice` and `tgzr.libs.package_management`, then `uv sync` and `migrate`. If `migrate` fails, the marker `/org/.tgzr/migrate-pending` stays, and the next start retries it. Take a backup before upgrading.
- **Without Docker:** `uvx --from tgzr.orgs.org==<version> tgzr.orgs.org pin-org-version . <version>` (or edit the `tgzr.orgs.org` pin in `pyproject.toml`), then `uv lock --upgrade-package tgzr.orgs.org --upgrade-package tgzr.orgs.connect --upgrade-package tgzr.libs.nice --upgrade-package tgzr.libs.package_management && uv sync && uv run tgzr.orgs.org migrate`.

The org refuses to start while migrations are pending.

**Upgrading to 0.400:** no org is carried over (V3-D85). An org refuses to start (and `migrate` refuses to run) on a log written before 0.400: create a new org with `init`, set `TGZR_ORG_ADMIN_EMAIL`, and set it up again. `TGZR_ORG_ROLE_PERMISSIONS` is gone: use groups, relations and `TGZR_ORG_ACCESS_SEED`.

## 9. Operations

- `GET /health` returns `{"status": "ok"|"degraded", "errors": {...}}`. It reports degraded when a projection or reaction is failing (it keeps retrying). It needs no token, so wire it to your monitoring.
- `GET /info` returns the org version, the installed modules and the auth configuration. It is public.
- The optional admin UI at `/adminui` shows the same status, and the event log, in a browser (see Admin UI).
- Logs go to stdout, and start with the version of the org and of each module; use `tgzr.orgs.org -v run` for more detail. Tokens and secrets are never logged.
- `tgzr.orgs.org projections rebuild <name>|--all` replays the log into a projection, e.g. after fixing a module bug.
- The event log is append-only and is never edited or deleted, including when a module is uninstalled.
