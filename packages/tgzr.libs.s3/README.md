# tgzr.libs.s3

The boto3 code shared by tgzr's S3 users (V3-D47, V3-D63):

- `tgzr.orgs.org[s3]`: the org's S3 blob store (`BLOB_STORE=s3`);
- `tgzr.orgs.modules.storage_s3`: the STS broker issuing a storage's short-lived keys;
- `tgzr.edge.storage.s3`: the S3 storage backend on clients.

`client(service, access_key_id=..., secret_access_key=..., endpoint_url=..., region=...)` builds a
boto3 client for AWS or any S3-compatible service. `call(what, fn, **kw)` calls it and turns
boto3's errors into an `S3Error` naming what failed, with `missing` (no such object or bucket)
and `denied` (the keys do not allow it).

```python
from tgzr.libs.s3 import S3Error, call, client

s3 = client("s3", access_key_id=key_id, secret_access_key=secret, endpoint_url="https://minio.example")
try:
    call("read the blob", s3.head_object, Bucket="studio", Key="blobs/ab/cd/abcd...")
except S3Error as e:
    if not e.missing:
        raise
```

Python 3.10 or newer: the storage backend runs inside native apps' embedded Python (V3-D61).
