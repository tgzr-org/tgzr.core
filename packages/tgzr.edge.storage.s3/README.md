# tgzr.edge.storage.s3

The S3 storage backend for `tgzr.libs.storage` (V3-D63): boto3 with the short-lived keys the
org issues (`tgzr.orgs.modules.storage_s3`), renewed before they expire. A folder is a common
prefix; an empty folder is a zero-byte `<folder>/` object. The org module installs it on every
member's desktop.
