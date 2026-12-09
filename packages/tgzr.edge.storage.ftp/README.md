# tgzr.edge.storage.ftp

The FTP storage backend for `tgzr.libs.storage` (V3-D63): stdlib `ftplib`, FTPS (explicit
TLS, protected data) unless the storage's `tls` is off. Listings use MLSD (RFC 3659). The org
module `tgzr.orgs.modules.storage_ftp` installs it on every member's desktop.
