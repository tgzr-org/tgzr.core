---
name: tgzr-storage
description: Use tgzr storages (V3-D63), the org's named places apps move files to and from (a NAS, S3, FTP), or add a storage type. Use when an app, a script, a native app or a reactor pulls, pushes, lists, creates or deletes files in a storage (StorageService, tgzr.libs.storage.Storages), when configuring a storage on a computer (local folder and its .tgzr/local_folder.json marker, client fields, keyring), when writing a storage type (a StorageType contract, a StorageTypeProvider with its issue function contributed to storage.types, a StorageBackend with the tgzr.storage.backends entry point), when testing a backend (tgzr.libs.storage.testing.FakeOrg), or when reacting to storage.Storage events.
---

# Storages for tgzr

A **storage** is a named place the org defines once (`renders`, `partner-ftp`) with a
**type** and the type's configuration. Members' apps move files between it and each
computer's **local folder** for it. The org decides who may use each storage, and it issues
the credentials at each use.

| Package | Role |
|---|---|
| `tgzr.orgs.modules.storage` | the org module: definitions (`storage.Storage`), types, `storage.credentials`; the NAS type |
| `tgzr.libs.storage` | the client side without UI: backends, this computer's configuration, `Storages`, `StorageService`; ships this skill |
| `tgzr.edge.nice_apps.storage` | the Storage app: local folders, browse, pull and push; admins define storages |
| `tgzr.orgs.modules.storage_s3` + `tgzr.edge.storage.s3` | S3: the org is a broker (STS AssumeRole, keys limited to the bucket and prefix) |
| `tgzr.orgs.modules.storage_ftp` + `tgzr.edge.storage.ftp` | FTP: the org gives the account's password, from an org secret |

## One way to decide each thing

| What | Decided by |
|---|---|
| a storage's definition (type, configuration) | the org (admins, `storage:admin`) |
| who may use it | grants of `user` on `storage:storage:<id>` (`storage:use`); the Storage app grants every member by default |
| its credentials | the type's `issue` on the org, at each use; the client keeps them in memory and renews them 5 minutes before they expire |
| the backend | the installed backend for the type (entry point group `tgzr.storage.backends`); the type's module installs it on desktops |
| the local folder, client fields | the person, on this computer: `orgs/<org>/people/<person>/apps/storage/config.json` in the home; `SecretStr` client fields in the OS keyring. People who share a home each have their own |

Anything missing is an error that says what to do (`NotConfigured`, `NotAllowed`, `NoBackend`,
`UnknownStorage`, `InvalidPath`, all `StorageError`). Never guess a path.

**The local folder's marker** (V3-D71): `<local folder>/.tgzr/local_folder.json` (`org`,
`storage`, `storage_id`, `type`, a random `token`, `computer`, `set_at`; no secrets), written by
`tgzr.libs.storage` for every type (`tgzr.libs.storage.local_folder`). A local folder the
storage itself sees (a NAS folder, inside it, holding it, or another mount of it), or one that
is, holds or is inside another storage's local folder, is refused with `LocalFolderClash` (a
`NotConfigured`): when it is set, and when the storage opens. A tool can read the marker to find
a file's storage offline.

## Using storages

Paths are POSIX and relative to the storage's root (`""` is the root). `..` and `.tgzr` (tgzr's
own sidecars) are refused. `pull` and `push` take a file or a folder (walked) and return the
storage paths copied; files in sync since their last copy are skipped. `delete` acts on the
storage only: the local copy stays.

**Conflicts:** `pull` and `push` raise `Conflict` (its `.paths`, nothing copied) when they would
overwrite a file changed on the other side since its last copy, or one never copied by tgzr from
this computer whose content differs. Ask the user (a dialog in a UI), then call again with
`force=True`; headless, let the error tell. **Status:** `Storage.browse(path)` gives `Item`s with
`where` (`storage`, `local`, `both`) and, for a file on both sides, `status` (`in_sync`,
`changed_here`, `changed_there`, `conflict`, `unknown`) from this computer's record
(`<apps/storage>/sync.sqlite`, sizes and times: no request). `Storage.details(path)` reads the
last push's stamp (content hash, pusher's member id, time) and compares contents; show the
pusher with `storage.member_names` (the storage holds only the opaque id).

```python
# a NiceApp
from tgzr.libs.storage import StorageService

storage = app.require(StorageService)


async def fetch() -> None:
    files = await storage.get().pull("renders", "shots/sh010", on_progress=lambda done, total, path: ...)
    await storage.get().push("renders", "shots/sh010/comp_v003.exr")
    await storage.get().create("renders", "shots/sh020", folder=True)  # or an empty file
    entries = await storage.get().list("renders", "shots")  # Entry: path, is_dir, size, modified
```

A script or a native app gets the same service from its runtime (`tgzr run --with-services`).
It finds this computer's configuration through `TGZR_HOME`, which the agent sets for its runs.

```python
import asyncio
from tgzr.orgs.connect.script import current
from tgzr.libs.storage import StorageService

asyncio.run(current.service(StorageService).pull("renders", "shots/sh010"))
```

Without services (a tool, a reactor), use `Storages` with an org session and a
folder for the configuration:

```python
from tgzr.libs.storage import Storages, storages_folder
from tgzr.orgs.connect import person_of
from tgzr.orgs.connect.home import person_apps_dir

person = person_of(session.tokens.access_token())
storages = Storages(session.org_url, storages_folder(person_apps_dir(home, session.org_url, person)), session)
storages.set_local_root("renders", "/work/renders")  # once per computer: checked, created, marked
with storages.storage("renders") as renders:  # closes the backend's connections
    renders.pull("shots/sh010")
```

A reactor that moves files needs its service principal granted on the storage.

## Adding a storage type

A type is two packages, like `storage_ftp`: an **org module**, which owns the contract and
issues the credentials, and a **backend** that clients install.

```python
# acme/storage_github/contract.py  (Python 3.10: backends run in native apps)
from pydantic import BaseModel, ConfigDict
from tgzr.orgs.contract import SecretRef
from tgzr.orgs.modules.storage.contract import StorageType


class GithubConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repo: str
    branch: str = "main"
    app_id: int
    installation_id: int
    private_key: SecretRef  # the name of an org secret, never the value


GITHUB = StorageType(name="github", title="GitHub", config=GithubConfig)
# client=AModel for fields each computer sets (SecretStr fields go to the keyring)

# acme/storage_github/server.py  (the org: [org] extra)
from tgzr.orgs.modules.storage.contract import Credentials
from tgzr.orgs.modules.storage.server import StorageTypeProvider
from tgzr.orgs.org.modules import Module, ModuleContext


def issue(config: GithubConfig, ctx: ModuleContext, who: str) -> Credentials:
    key = ctx.secret(config.private_key)  # the org secret's value, on the org only
    token, expires = installation_token(config, key)  # a broker: short-lived, never the key
    return Credentials(values={"token": token}, expires_at=expires)


module = Module(
    namespace="storage_github",
    version=__version__,
    publisher="acme",
    org_api=">=3,<4",
    requires=("storage",),
    contributes={"storage.types": [StorageTypeProvider(GITHUB, issue)]},
    edge_requirements=lambda edge: (
        ["acme.storage_github_backend==1.*"] if edge.client_name == "tgzr.edge.nice_client" else []
    ),
)
```

- **`issue`**: one way per type. Use short-lived credentials when the service has them (a
  broker: S3 STS, a GitHub App token). Give the secret itself only when it has nothing
  short-lived (FTP). Give nothing when the OS decides (NAS). `who` is the caller's actor id;
  name the service's session after it so its logs show who did what. Raise `CommandRejected`
  saying what failed.
- The org validates a definition with the type's `config` and checks that every `SecretRef`
  names an existing secret. It refuses an unknown type and names the module to install.

```python
# acme/storage_github_backend/__init__.py  (no UI toolkit, Python 3.10)
from tgzr.libs.storage import Entry, NotFound, StorageBackend, StorageError


class GithubBackend(StorageBackend):
    type = GITHUB

    def __init__(self, config, credentials, client): ...  # connect with credentials.values
    def stat(self, path: str) -> Entry | None: ...
    def list(self, path: str) -> list[Entry]: ...  # NotFound when no such folder
    def download(self, path: str, dest: Path) -> None: ...
    def upload(self, src: Path, path: str, stamp: Stamp) -> Entry: ...  # parents too; stores the stamp
    def read_stamp(self, path: str) -> Stamp | None: ...  # None: none, or the file changed since
    def make_folder(self, path: str) -> None: ...  # parents too, no error if it exists
    def delete(self, path: str) -> None: ...  # a folder with its content
    def close(self) -> None: ...
```

```toml
[project.entry-points."tgzr.storage.backends"]
github = "acme.storage_github_backend:GithubBackend"
```

`Storage` does the rest: folder walks, the local folder, and renewing credentials (by
building the backend again).

**Optional:** `local_folder_problem(self, local: Path, marker: LocalMarker) -> str | None`, the
reason the storage sees this computer's local folder (pulls and pushes would copy files onto
themselves), or None; the default cannot tell. The NAS backend compares resolved paths and looks
for the marker's `token` in its folder. Called once per `Storage`, the backend built.

**Test a backend without an org:**

```python
from tgzr.libs.storage.testing import FakeOrg, row

org = FakeOrg([row("code", "github", config)], credentials=Credentials(values={"token": "t"}))
storages = org.storages(tmp_path / "cfg", {"github": GithubBackend})
storages.config.set_local_root("code", str(tmp_path / "local"))  # unchecked; the marker is written at opening
with storages.storage("code") as s:
    assert s.pull("docs") == [...]
```

For the org side, use the org fixtures (`from org_conftest import *`) with
`first_party_modules` returning `[storage_module, your_module]`. Create the secret with the
`secrets.Secret` `create` command before the storage, and grant `user` on
`storage_object(id)` before asking for credentials. See the tests of
`tgzr.orgs.modules.storage_ftp` and `storage_s3`.

## Reacting to storages

`storage.Storage.Created`, `Updated` and `Deleted` (`storage:read`) carry the name, the type
and the configuration, and never a secret. The contract exports the typed events
(`StorageCreated`...). Subscribe by name, like any org event.
