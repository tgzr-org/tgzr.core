# tgzr.orgs.modules.storage

A [tgzr.orgs.org](../tgzr.orgs.org) module: **storages**, named places of the studio (a NAS,
an S3 bucket, an FTP server...) that apps move files to and from (V3-D63, `storage.md` in
`tgzr.pm.claude`).

- An org admin defines a storage: a unique name, a **type**, the type's configuration.
  Projects choose a storage through their own settings keys (a field holding its name).
- **Types come from modules.** This module provides `nas` (a folder every computer mounts);
  `tgzr.orgs.modules.storage_s3` and `tgzr.orgs.modules.storage_ftp` add S3 and FTP. A type
  module contributes a `StorageTypeProvider` to the extension point `storage.types` and
  installs its client backend through `edge_requirements`.
- **Credentials** are issued by the org, per storage and per caller (`storage.credentials`):
  short-lived from the service when the type brokers them (S3), the secret itself when the
  service has nothing short-lived (FTP), nothing when the OS decides (NAS). Configurations name
  org secrets (`SecretRef`, the `secrets` builtin), never hold them.
- Every member's client gets the Storage app (`tgzr.edge.nice_apps.storage`); client code uses
  `tgzr.libs.storage`.

Contract-first (V3-D10): the base install is `contract.py` only (Python 3.10 and up, it also
runs inside native apps); the org installs `tgzr.orgs.modules.storage[org]`.

## What it provides

Namespace `storage`, publisher `platform`, org module API `>=2.1,<3`.

**Aggregate** `storage.Storage` (read permission `storage:read`):

| Command | Event | Permission |
|---|---|---|
| `create {name, type, config, description}` | `storage.Storage.Created {name, type, config, description}` | `storage:admin` |
| `update {config, description}` | `storage.Storage.Updated {name, type, config, description}` | `storage:admin` |
| `delete {}` | `storage.Storage.Deleted {name, type}` | `storage:admin` |

**Queries:** `storage.storages` (the live storages), `storage.types` (installed types and their
JSON Schemas), `storage.credentials {name}` (needs `storage:use` on `storage:storage:<id>`).

**Permissions:** `storage:read` (org members), `storage:use` (relation `user` on the storage,
granted per storage with `access.grant`), `storage:admin` (org admins).

## Adding a type

```python
# contract.py of tgzr.orgs.modules.storage_github (imports without the org)
class GithubConfig(BaseModel):
    repo: str
    app_id: int
    installation_id: int
    private_key: SecretRef


GITHUB = StorageType(name="github", title="GitHub", config=GithubConfig)


# server.py
def issue(config: GithubConfig, ctx: ModuleContext, who: str) -> Credentials:
    token = mint_installation_token(config, ctx.secret(config.private_key))
    return Credentials(values={"token": token.value}, expires_at=token.expires_at)


module = Module(
    namespace="storage_github",
    version=__version__,
    publisher="platform",
    org_api=">=2.1,<3",
    requires=("storage",),
    contributes={"storage.types": [StorageTypeProvider(GITHUB, issue)]},
    edge_requirements=lambda edge: ["tgzr.edge.storage.github"] if edge.client_name == "tgzr.edge.nice_client" else [],
)
```

The client side is a `tgzr.libs.storage.StorageBackend` in the entry point group
`tgzr.storage.backends` (see `tgzr.libs.storage`).
