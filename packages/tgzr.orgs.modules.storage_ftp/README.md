# tgzr.orgs.modules.storage_ftp

The FTP storage type for the `storage` module (V3-D63, `storage.md` in `tgzr.pm.claude`).

- **Configuration:** `host`, `port` (21), `root` (the storage's folder on the server), `tls`
  (FTPS, on by default), `user`, and `password`: the name of an org secret (Admin > Secrets).
- **Credentials:** FTP has nothing short-lived, so the org gives the password itself to the
  members granted on the storage (`storage:use`); the client keeps it in memory only.
- **Clients:** every member's desktop gets `tgzr.edge.storage.ftp` (the backend).

The base install is the contract only (`tgzr.orgs.modules.storage_ftp.contract`); the org
installs `[org]`.
