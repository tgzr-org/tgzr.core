# tgzr.libs.storage

Storages on clients (V3-D63, `storage.md` in `tgzr.pm.claude`), without UI: the Storage app,
other NiceApps, scripts and native apps use it.

- **Backends:** a storage type's operations on a client, a `StorageBackend` named by an entry
  point of the group `tgzr.storage.backends` (`nas` is here; S3 and FTP are
  `tgzr.edge.storage.s3` and `tgzr.edge.storage.ftp`).
- **This computer's configuration:** per storage, the local folder and the type's client
  fields, in `orgs/<org>/people/<person>/apps/storage/config.json` of the home; `SecretStr` client fields in the
  OS keyring.
- **`Storages(org_url, folder, session)`** and **`Storage`**: `list`, `create` (an empty file
  or a folder), `pull` and `push` (a file, or a folder walked), `delete`; credentials issued by
  the org, renewed before they expire.
- **`StorageService`**: the same by storage name, async; the Storage app provides it in the
  client, this package's service package to scripts and native apps (`TGZR_HOME`).

```python
from tgzr.libs.storage import Storages, storages_folder

storages = Storages(session.org_url, storages_folder(apps_dir), session)
with storages.storage("renders") as renders:
    renders.pull("shots/sh010")
```

Python 3.10 and up (native apps' embedded Python). The skill `tgzr-storage` explains how to
add a storage type.
