"""Optional blob store (spec: open question "Does the org store files?").

Proposed default, implemented: no file storage beyond an optional,
content-addressed blob store that events reference by SHA-256. Blobs are
immutable; the same content is stored once.

Backends: ``local`` (disk) and ``s3`` (any S3-compatible bucket, V3-D47:
:mod:`tgzr.orgs.org.blobs_s3`, with the ``tgzr.orgs.org[s3]`` extra), both
behind the :class:`BlobStore` protocol.

Blobs are immutable but can be deleted (V3-D76: a module's retention removes the
blobs nothing references anymore; the module tracks its references).

Blobs are NOT covered by crypto-shredding: modules must not put personal data
in blobs (or must keep it in encrypted personal event fields instead).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import BinaryIO, Protocol

from pydantic import BaseModel

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class BlobTooLarge(Exception):
    pass


class BlobStoreUnavailable(Exception):
    """The store could not be reached or refused the operation (a remote backend); the
    message says what failed."""


class BlobRef(BaseModel):
    sha256: str
    size: int
    content_type: str


class BlobStore(Protocol):
    def begin(self) -> BlobWriter: ...
    def open(self, sha256: str) -> tuple[BinaryIO, BlobRef] | None: ...
    def delete(self, sha256: str) -> bool: ...
    def stat(self, sha256: str) -> BlobRef | None: ...
    def check(self) -> None: ...  # raises BlobStoreUnavailable
    def describe(self) -> dict[str, str]: ...  # what to show admins (never a secret)


class BlobWriter:
    """Streams content to a temp file while hashing; ``commit`` publishes it."""

    def __init__(self, root: Path, max_bytes: int):
        self.root = root
        self.max_bytes = max_bytes
        (root / "tmp").mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=root / "tmp")
        self._f = os.fdopen(fd, "wb")
        self._tmp = Path(name)
        self._h = hashlib.sha256()
        self.size = 0

    def write(self, chunk: bytes) -> None:
        self.size += len(chunk)
        if self.size > self.max_bytes:
            self.abort()
            raise BlobTooLarge(f"blob exceeds {self.max_bytes} bytes")
        self._h.update(chunk)
        self._f.write(chunk)

    def commit(self, content_type: str) -> BlobRef:
        self._f.close()
        digest = self._h.hexdigest()
        dest = self.root / digest[:2] / digest[2:4] / digest
        dest.parent.mkdir(parents=True, exist_ok=True)
        ref = BlobRef(sha256=digest, size=self.size, content_type=content_type or "application/octet-stream")
        if dest.exists():
            self._tmp.unlink(missing_ok=True)  # deduplicated
        else:
            os.replace(self._tmp, dest)
            dest.with_suffix(".json").write_text(ref.model_dump_json())
        return ref

    def abort(self) -> None:
        if not self._f.closed:
            self._f.close()
        self._tmp.unlink(missing_ok=True)


class LocalBlobStore:
    def __init__(self, root: Path | str, max_bytes: int):
        self.root = Path(root)
        self.max_bytes = max_bytes
        self.root.mkdir(parents=True, exist_ok=True)

    def begin(self) -> BlobWriter:
        return BlobWriter(self.root, self.max_bytes)

    def open(self, sha256: str) -> tuple[BinaryIO, BlobRef] | None:
        if not SHA256_RE.match(sha256):
            return None
        path = self.root / sha256[:2] / sha256[2:4] / sha256
        if not path.is_file():
            return None
        ref = BlobRef(**json.loads(path.with_suffix(".json").read_text()))
        return open(path, "rb"), ref  # noqa: SIM115 (caller closes)

    def stat(self, sha256: str) -> BlobRef | None:
        """A blob's size and content type, without opening it; None when it is not there."""
        if not SHA256_RE.match(sha256):
            return None
        meta = self.root / sha256[:2] / sha256[2:4] / f"{sha256}.json"
        if not meta.is_file():
            return None
        return BlobRef(**json.loads(meta.read_text()))

    def check(self) -> None:
        """The folder is there and writable (BlobStoreUnavailable otherwise)."""
        if not self.root.is_dir() or not os.access(self.root, os.W_OK | os.X_OK):
            raise BlobStoreUnavailable(f"the blob folder {self.root} is missing or not writable")

    def describe(self) -> dict[str, str]:
        return {"backend": "local", "folder": str(self.root)}

    def delete(self, sha256: str) -> bool:
        """Remove a blob and its metadata; False when it was not there. The caller makes
        sure nothing references it anymore (content addressing shares identical files)."""
        if not SHA256_RE.match(sha256):
            return False
        path = self.root / sha256[:2] / sha256[2:4] / sha256
        existed = path.is_file()
        path.unlink(missing_ok=True)
        path.with_suffix(".json").unlink(missing_ok=True)
        return existed
