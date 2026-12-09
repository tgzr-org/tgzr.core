# tgzr.edge.nice_apps.storage

Storage for `tgzr.edge.nice_client` (V3-D63, `storage.md` in `tgzr.pm.claude`): the org's
storages on this computer.

- **Storages page:** each storage with this computer's local folder (and its type's client
  fields, if any), Browse. Admins (`storage:admin`) also define storages with the type's own
  form (a picker of the org's secrets for secret fields), edit and delete them, and choose who
  may use each (every member, by default; other grants on the org's Access page).
- **Browse page** (`/apps/storage/browse/<name>?path=<folder>`: reload, Back and links reopen
  the folder): what is in the storage and in the local folder together, with one icon per item
  for where it is (both, the storage only: pull it, here only: push it). The folder's toolbar:
  Refresh, Pull, Push, New folder, New file, show it on this computer, Delete. Each item's
  toolbar: Pull and Push (disabled when there is nothing to copy); its menu: Open, Details, Show on
  this computer (the file manager), Copy the local path, Delete. The status icon comes first,
  then the file or folder icon next to its name. One operation at a time, with its progress.
- **`StorageService`** (`tgzr.libs.storage`): the client's implementation, for other apps.

The org module `tgzr.orgs.modules.storage` gives this app to every member.
