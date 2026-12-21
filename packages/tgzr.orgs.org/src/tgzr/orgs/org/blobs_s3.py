"""The org's blobs in an S3-compatible bucket (V3-D47): ``BLOB_STORE=s3``.

Needs the ``tgzr.orgs.org[s3]`` extra (``tgzr.libs.s3``, boto3). Same contract as the local
store (:mod:`tgzr.orgs.org.blobs`):

- an object per blob, keyed by its SHA-256 (``<prefix>/<aa>/<bb>/<sha256>``), immutable, its
  content type kept as the object's ``Content-Type`` (no metadata file);
- an upload is streamed to a local temp file while it is hashed (``BLOB_DIR/tmp``), then sent
  once its address is known; bytes already in the bucket are not sent again;
- deleting removes the object (the blob links decide when, V3-D79).

The org's backup does not copy the bucket: its own versioning or backups cover it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, BinaryIO

from tgzr.libs.s3 import S3Error, call, client

from .blobs import SHA256_RE, BlobRef, BlobStoreUnavailable, BlobWriter

__all__ = ["S3BlobStore"]


class _S3Writer(BlobWriter):
    def __init__(self, store: S3BlobStore) -> None:
        super().__init__(store.tmp_root, store.max_bytes)
        self.store = store

    def commit(self, content_type: str) -> BlobRef:
        self._f.close()
        digest = self._h.hexdigest()
        ref = BlobRef(sha256=digest, size=self.size, content_type=content_type or "application/octet-stream")
        try:
            if self.store.head(digest) is None:  # else: deduplicated
                self.store.call(
                    "store the blob",
                    self.store.s3.upload_file,
                    Filename=str(self._tmp),
                    Bucket=self.store.bucket,
                    Key=self.store.key(digest),
                    ExtraArgs={"ContentType": ref.content_type},
                )
        finally:
            self._tmp.unlink(missing_ok=True)
        return ref


def _no_blob(e: S3Error) -> bool:
    """The object is not there (a missing bucket is a broken store, not a missing blob; a HEAD
    answers a bare 404 for both)."""
    return e.missing and e.code != "NoSuchBucket"


class S3BlobStore:
    """Blobs in ``bucket`` under ``key_prefix``; ``tmp_root``: a local folder for uploads in
    progress."""

    def __init__(
        self,
        *,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        max_bytes: int,
        tmp_root: Path | str,
        endpoint_url: str = "",
        region: str = "",
        key_prefix: str = "",
    ) -> None:
        self.bucket = bucket
        self.endpoint_url = endpoint_url
        self.region = region
        self.prefix = key_prefix.strip("/")
        self.max_bytes = max_bytes
        self.tmp_root = Path(tmp_root)
        self.s3 = client(
            "s3",
            access_key_id=access_key_id,
            secret_access_key=secret_access_key,
            endpoint_url=endpoint_url,
            region=region,
        )

    def check(self) -> None:
        """Refuse to start when the bucket cannot be reached with these keys."""
        try:
            call(f"reach the bucket {self.bucket!r}", self.s3.head_bucket, Bucket=self.bucket)
        except S3Error as e:
            raise BlobStoreUnavailable(str(e)) from e

    def describe(self) -> dict[str, str]:
        """The store's settings for admins (never the secret key)."""
        return {
            "backend": "s3",
            "bucket": self.bucket,
            "endpoint": self.endpoint_url or "AWS",
            "region": self.region or "(default)",
            "prefix": self.prefix or "(none)",
            "uploads in progress": str(self.tmp_root),
        }

    def stat(self, sha256: str) -> BlobRef | None:
        """A blob's size and content type, without reading it; None when it is not there."""
        if not SHA256_RE.match(sha256):
            return None
        got = self.head(sha256)
        if got is None:
            return None
        return BlobRef(
            sha256=sha256,
            size=got["ContentLength"],
            content_type=got.get("ContentType") or "application/octet-stream",
        )

    def key(self, sha256: str) -> str:
        return "/".join(p for p in (self.prefix, sha256[:2], sha256[2:4], sha256) if p)

    def call(self, what: str, fn: Any, **kw: Any) -> Any:
        try:
            return call(what, fn, **kw)
        except S3Error as e:
            raise BlobStoreUnavailable(str(e)) from e

    def head(self, sha256: str) -> dict[str, Any] | None:
        """The object's head, or None when it is not there."""
        try:
            return call("read the blob", self.s3.head_object, Bucket=self.bucket, Key=self.key(sha256))
        except S3Error as e:
            if _no_blob(e):
                return None
            raise BlobStoreUnavailable(str(e)) from e

    def begin(self) -> BlobWriter:
        return _S3Writer(self)

    def open(self, sha256: str) -> tuple[BinaryIO, BlobRef] | None:
        if not SHA256_RE.match(sha256):
            return None
        try:
            got = call("read the blob", self.s3.get_object, Bucket=self.bucket, Key=self.key(sha256))
        except S3Error as e:
            if _no_blob(e):
                return None
            raise BlobStoreUnavailable(str(e)) from e
        ref = BlobRef(
            sha256=sha256,
            size=got["ContentLength"],
            content_type=got.get("ContentType") or "application/octet-stream",
        )
        return got["Body"], ref  # a stream; the caller closes it

    def delete(self, sha256: str) -> bool:
        """Remove a blob; False when it was not there. The caller makes sure nothing
        references it anymore (content addressing shares identical files)."""
        if not SHA256_RE.match(sha256) or self.head(sha256) is None:
            return False
        self.call("delete the blob", self.s3.delete_object, Bucket=self.bucket, Key=self.key(sha256))
        return True
