# tgzr.edge.nice_apps.storage

Storage for `tgzr.edge.nice_client` (V3-D63, `storage.md` in `tgzr.pm.claude`): the org's
storages on this computer.

- **Storages page:** each storage with this computer's local folder (and its type's client
  fields, if any), Browse. Admins (`storage:admin`) also define storages with the type's own
  form (a picker of the org's secrets for secret fields), edit and delete them, and choose who
  may use each (every member, by default; other grants on the org's Access page).
- **Browse page** (`/apps/storage/browse/<name>?path=<folder>[&item=<file>]`: reload, Back
  and links reopen the folder): what is in the storage and in the local folder together, with
  one icon per item for where it is (both, the storage only: pull it, here only: push it). The
  status icon comes first, then the file or folder icon next to its name. One operation at a
  time, with its progress.
  - **Actions (V3-D58):** the folder's toolbar (`storage.folder_toolbar`: Refresh, Pull, Push,
    Create Folder, Reveal in File Manager), the folder's menu (`storage.folder_menu`: New
    folder, New file, Delete from the storage) and each item's menu (`storage.item_menu`: Open,
    Details, Reveal in File Manager, Copy the local path, Delete) are actions; other apps add
    theirs there. Create Folder, New folder, New file and Create empty file create on this
    computer only (Push puts them in the storage). Each item's own Pull and Push stay buttons (disabled
    when there is nothing to copy).
  - **Paths that do not exist yet:** a folder that exists neither in the storage nor on this
    computer opens anyway ("does not exist yet"), and its toolbar offers **Create Folder** (on
    this computer). The breadcrumb parts that do not exist are in the warning color, with a
    tooltip. `item=<file>` shows that file even when it does not exist yet, with its own
    toolbar (`storage.missing_item_toolbar`: **Create empty file**, on this computer) and menu
    (`storage.missing_item_menu`), where other apps add "create it with a default content".
- **Browse Files** (an action in the Entity Browser's details, with naming, V3-D64): the
  entity's storage path (with a copy button) and, for each storage, its local folder with a
  toolbar (`storage.path_toolbar`): **Show in Storage** opens the browser there (a path with an
  extension: its folder, showing the file). With exactly one storage set on this computer, it
  opens that browser directly, without the dialog.
- **`StorageService`** (`tgzr.libs.storage`): the client's implementation, for other apps.

The org module `tgzr.orgs.modules.storage` gives this app to every member.
