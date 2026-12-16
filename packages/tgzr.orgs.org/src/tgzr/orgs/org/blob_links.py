"""Blob purposes and links (V3-D79).

A module declares purposes (``Module(blob_purposes={"attachments": BlobPurpose(write=...,
read=...)})``, named ``<namespace>.<name>``). An upload with ``?for=<purpose>@<object>`` needs
the purpose's write permission on the object and records a link; a read is allowed through any
link whose purpose's read permission the caller holds on its object. When a module releases
the last link of a blob, the org deletes the blob.

Links live in ``org_blob_links``, a plain table outside the event store (core migration 0002).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Column, DateTime, Engine, MetaData, String, Table, delete, func, insert, select
from sqlalchemy.exc import IntegrityError

__all__ = ["BlobPurpose", "BlobLinks", "blob_links"]


@dataclass(frozen=True)
class BlobPurpose:
    """What a module uses blobs for: the permissions to upload and to read them, checked on the
    object each blob is linked to."""

    write: str
    read: str


_md = MetaData()
blob_links = Table(
    "org_blob_links",
    _md,
    Column("sha256", String(64), primary_key=True),
    Column("purpose", String(200), primary_key=True),
    Column("object", String(400), primary_key=True),
    Column("uploader", String(400), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)


class BlobLinks:
    """The org's blob links, and the blob deletion when the last one goes."""

    def __init__(self, engine: Engine, read_engine: Engine, blobs: Any):
        self.engine = engine
        self.read_engine = read_engine
        self.blobs = blobs

    def link(self, sha256: str, purpose: str, obj: str, uploader: str) -> None:
        t = blob_links
        with self.engine.begin() as conn:
            exists = conn.execute(
                select(t.c.sha256).where(t.c.sha256 == sha256, t.c.purpose == purpose, t.c.object == obj)
            ).first()
            if exists is None:
                try:
                    conn.execute(
                        insert(t).values(
                            sha256=sha256, purpose=purpose, object=obj, uploader=uploader, created_at=datetime.now(UTC)
                        )
                    )
                except IntegrityError:  # a concurrent upload of the same bytes for the same place
                    pass

    def links(self, sha256: str) -> list[tuple[str, str]]:
        """(purpose, object) of each link of a blob."""
        t = blob_links
        with self.read_engine.connect() as conn:
            return [
                (r.purpose, r.object) for r in conn.execute(select(t.c.purpose, t.c.object).where(t.c.sha256 == sha256))
            ]

    def release(self, sha256: str, purpose: str, obj: str) -> bool:
        """Remove one link; delete the blob when no link is left. True when the blob was deleted."""
        t = blob_links
        with self.engine.begin() as conn:
            conn.execute(delete(t).where(t.c.sha256 == sha256, t.c.purpose == purpose, t.c.object == obj))
            left = conn.execute(select(func.count()).select_from(t).where(t.c.sha256 == sha256)).scalar_one()
        if left == 0 and self.blobs is not None:
            return bool(self.blobs.delete(sha256))
        return False
