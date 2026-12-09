# tgzr.orgs.modules.storage_s3

The S3 storage type for the `storage` module (V3-D63, `storage.md` in `tgzr.pm.claude`).

- **Configuration:** `bucket`, `prefix` (the storage's folder in it), `region`, `endpoint_url`
  (an S3-compatible service with STS; empty for AWS), `access_key_id` and
  `secret_access_key` (the name of an org secret) of a long-lived key allowed to assume
  `role_arn`, and `duration` (seconds the issued keys last, 900 to 43200).
- **Credentials:** the org is a broker. For each member granted on the storage
  (`storage:use`) it calls STS AssumeRole with a session policy limited to the bucket and
  prefix, and gives the short-lived keys; the long-lived key never leaves the org. The session
  is named after the member (`tgzr-<subject>`), so the service's logs show who did what.
- **Clients:** every member's desktop gets `tgzr.edge.storage.s3` (the backend), which renews
  the keys before they expire.

The role needs a trust policy allowing the long-lived key's user to assume it, and
permissions on the bucket at least as wide as the session policy.

The base install is the contract only (`tgzr.orgs.modules.storage_s3.contract`); the org
installs `[org]` (boto3).
