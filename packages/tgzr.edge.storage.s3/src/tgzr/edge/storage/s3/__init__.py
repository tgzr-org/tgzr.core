"""The S3 storage backend (V3-D63): boto3 with the short-lived keys the org issues.

A storage path is an object key under the storage's prefix. A folder is a common prefix; an
empty folder is kept as a zero-byte ``<folder>/`` object, as S3 consoles do.

Stamps: S3 computes and checks each upload's SHA-256 (``ChecksumAlgorithm``) and keeps it with
the object; the pusher and the time are object metadata. An object overwritten by another tool
loses them. A multipart upload's checksum is a composite of its parts' (``<b64>-<parts>``):
:meth:`S3Backend.content_hash` splits a local file as the upload does to compare.
"""

from __future__ import annotations

import base64
import hashlib
from datetime import datetime
from pathlib import Path
from typing import Any

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.exceptions import BotoCoreError, ClientError
from s3transfer.utils import ChunksizeAdjuster
from tgzr.libs.storage import Entry, NotFound, Stamp, StorageBackend, StorageError
from tgzr.orgs.modules.storage.contract import Credentials
from tgzr.orgs.modules.storage_s3.contract import S3, S3Config

from ._version import __version__ as __version__

__all__ = ["S3Backend"]

DELETE_BATCH = 1000  # DeleteObjects' limit
PART = 64 * 1024 * 1024  # uploads from this size are multipart, in parts of this size (or more)
TRANSFER = TransferConfig(multipart_threshold=PART, multipart_chunksize=PART)
PUSHED_BY = "tgzr-pushed-by"  # object metadata (x-amz-meta-...)
PUSHED_AT = "tgzr-pushed-at"


def _b64_sha256(data: bytes) -> str:
    return base64.b64encode(hashlib.sha256(data).digest()).decode()


class S3Backend(StorageBackend):
    type = S3
    hash_kind = "s3-sha256"

    def __init__(self, config: S3Config, credentials: Credentials, client: Any) -> None:
        super().__init__(config, credentials, client)
        keys = credentials.values
        self.bucket = config.bucket
        self.prefix = config.key_prefix
        self.s3 = boto3.client(
            "s3",
            region_name=config.region,
            endpoint_url=config.endpoint_url or None,
            aws_access_key_id=keys["access_key_id"],
            aws_secret_access_key=keys["secret_access_key"],
            aws_session_token=keys["session_token"],
        )

    def _key(self, path: str) -> str:
        return "/".join(p for p in (self.prefix, path) if p)

    def _folder(self, path: str) -> str:
        """The key prefix of a folder's content (``""``: the bucket's root)."""
        key = self._key(path)
        return f"{key}/" if key else ""

    def _path(self, key: str) -> str:
        return key[len(self.prefix) + 1 :] if self.prefix else key

    def _call(self, what: str, call: Any, **kw: Any) -> Any:
        try:
            return call(**kw)
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "")
            if code in ("AccessDenied", "403"):
                raise StorageError(f"S3 refused to {what}: the issued keys do not allow it ({e})") from e
            raise StorageError(f"S3 could not {what}: {e}") from e
        except BotoCoreError as e:
            raise StorageError(f"S3 could not {what}: {e}") from e

    def _pages(self, prefix: str, delimiter: str | None) -> list[dict[str, Any]]:
        kw: dict[str, Any] = {"Bucket": self.bucket, "Prefix": prefix}
        if delimiter:
            kw["Delimiter"] = delimiter
        paginator = self.s3.get_paginator("list_objects_v2")
        return self._call(f"list {prefix or '/'}", lambda **k: list(paginator.paginate(**k)), **kw)

    def stat(self, path: str) -> Entry | None:
        if not path:
            return Entry(path="", is_dir=True)
        try:
            head = self.s3.head_object(Bucket=self.bucket, Key=self._key(path))
            return Entry(path=path, is_dir=False, size=head["ContentLength"], modified=head["LastModified"])
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") not in ("404", "NoSuchKey", "NotFound"):
                raise StorageError(f"S3 could not read {path!r}: {e}") from e
        answer = self._call(
            f"list {path!r}", self.s3.list_objects_v2, Bucket=self.bucket, Prefix=self._folder(path), MaxKeys=1
        )
        return Entry(path=path, is_dir=True) if answer.get("KeyCount", 0) else None

    def list(self, path: str) -> list[Entry]:
        prefix = self._folder(path)
        entries: list[Entry] = []
        found = False
        for page in self._pages(prefix, "/"):
            for common in page.get("CommonPrefixes", []):
                found = True
                entries.append(Entry(path=self._path(common["Prefix"].rstrip("/")), is_dir=True))
            for obj in page.get("Contents", []):
                found = True
                if obj["Key"] == prefix:  # the folder's own marker
                    continue
                entries.append(
                    Entry(path=self._path(obj["Key"]), is_dir=False, size=obj["Size"], modified=obj["LastModified"])
                )
        if not found and path:
            raise NotFound(f"no folder {path!r} in the storage")
        return sorted(entries, key=lambda e: e.path)

    def download(self, path: str, dest: Path) -> None:
        self._call(
            f"download {path!r}", self.s3.download_file, Bucket=self.bucket, Key=self._key(path), Filename=str(dest)
        )

    def upload(self, src: Path, path: str, stamp: Stamp) -> Entry:
        """S3 computes the hash itself (``stamp.hash`` is not sent): it checks what it got."""
        extra = {
            "ChecksumAlgorithm": "SHA256",
            "Metadata": {PUSHED_BY: stamp.pushed_by or "", PUSHED_AT: stamp.pushed_at.isoformat()},
        }
        self._call(
            f"upload {path!r}",
            self.s3.upload_file,
            Filename=str(src),
            Bucket=self.bucket,
            Key=self._key(path),
            ExtraArgs=extra,
            Config=TRANSFER,
        )
        head = self._head(path)
        return Entry(path=path, is_dir=False, size=head["ContentLength"], modified=head["LastModified"])

    def _head(self, path: str) -> dict[str, Any]:
        return self._call(
            f"read {path!r}", self.s3.head_object, Bucket=self.bucket, Key=self._key(path), ChecksumMode="ENABLED"
        )

    def read_stamp(self, path: str) -> Stamp | None:
        try:
            head = self._head(path)
        except StorageError:
            return None
        checksum = head.get("ChecksumSHA256")
        if not checksum:
            return None
        meta = head.get("Metadata", {})
        try:
            pushed_at = datetime.fromisoformat(meta[PUSHED_AT])
        except (KeyError, ValueError):
            pushed_at = head["LastModified"]  # stored by another tool
        return Stamp(checksum, meta.get(PUSHED_BY) or None, pushed_at)

    def content_hash(self, src: Path) -> str:
        """The checksum S3 gives a file uploaded like :meth:`upload` does."""
        size = src.stat().st_size
        with src.open("rb") as f:
            if size < PART:
                return _b64_sha256(f.read())
            part = ChunksizeAdjuster().adjust_chunksize(PART, size)
            digests = b"".join(hashlib.sha256(chunk).digest() for chunk in iter(lambda: f.read(part), b""))
        return f"{_b64_sha256(digests)}-{-(-size // part)}"

    def same_content(self, local_hash: str, stamp_hash: str) -> bool:
        """Compared without the parts count, which some S3 services leave out."""
        return local_hash.split("-", 1)[0] == stamp_hash.split("-", 1)[0]

    def make_folder(self, path: str) -> None:
        self._call(f"make folder {path!r}", self.s3.put_object, Bucket=self.bucket, Key=self._folder(path), Body=b"")

    def delete(self, path: str) -> None:
        entry = self.stat(path)
        if entry is None:
            raise NotFound(f"no file or folder {path!r} in the storage")
        if not entry.is_dir:
            self._call(f"delete {path!r}", self.s3.delete_object, Bucket=self.bucket, Key=self._key(path))
            return
        keys = [obj["Key"] for page in self._pages(self._folder(path), None) for obj in page.get("Contents", [])]
        for start in range(0, len(keys), DELETE_BATCH):
            batch = {"Objects": [{"Key": k} for k in keys[start : start + DELETE_BATCH]], "Quiet": True}
            answer = self._call(f"delete {path!r}", self.s3.delete_objects, Bucket=self.bucket, Delete=batch)
            if answer.get("Errors"):
                first = answer["Errors"][0]
                raise StorageError(f"S3 could not delete {first.get('Key')!r}: {first.get('Message')}")

    def close(self) -> None:
        self.s3.close()
