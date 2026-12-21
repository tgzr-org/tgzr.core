"""Blob purposes and links (V3-D79).

A module declares purposes (``Module(blob_purposes={"attachments": BlobPurpose(write=...,
read=...)})``, named ``<namespace>.<name>``). An upload with ``?for=<purpose>@<object>`` needs
the purpose's write permission on the object and records a link; a read is allowed through any
link whose purpose's read permission the caller holds on its object. When a module releases
the last link of a blob, the org deletes the blob.

Links live in ``org_blob_links``, a plain table outside the event store (core migration 0002).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Engine,
    MetaData,
    String,
    Table,
    delete,
    distinct,
    func,
    insert,
    or_,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError

from .blobs import BlobStoreUnavailable

__all__ = ["BlobPurpose", "BlobLinks", "blob_links"]

log = logging.getLogger("tgzr.orgs.org.blob_links")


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
    # core_0003: null for links made before; filled from the store when first shown.
    Column("size", BigInteger, nullable=True),
    Column("content_type", String(200), nullable=True),
)


class BlobLinks:
    """The org's blob links, and the blob deletion when the last one goes."""

    def __init__(self, engine: Engine, read_engine: Engine, blobs: Any):
        self.engine = engine
        self.read_engine = read_engine
        self.blobs = blobs

    def link(
        self,
        sha256: str,
        purpose: str,
        obj: str,
        uploader: str,
        size: int | None = None,
        content_type: str | None = None,
    ) -> None:
        t = blob_links
        with self.engine.begin() as conn:
            exists = conn.execute(
                select(t.c.sha256).where(t.c.sha256 == sha256, t.c.purpose == purpose, t.c.object == obj)
            ).first()
            if exists is None:
                try:
                    conn.execute(
                        insert(t).values(
                            sha256=sha256,
                            purpose=purpose,
                            object=obj,
                            uploader=uploader,
                            created_at=datetime.now(UTC),
                            size=size,
                            content_type=content_type,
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
            try:
                return bool(self.blobs.delete(sha256))
            except BlobStoreUnavailable as e:  # the link is gone: the blob stays, unreadable, until deleted by hand
                log.warning("blob %s has no link left but could not be deleted: %s", sha256, e)
        return False

    # -- read-only views (the Blobs pages: admin UI and the Manage app) ----------

    def summary(self) -> list[dict[str, Any]]:
        """Per purpose: links, distinct blobs, their total size (known sizes only) and how many
        sizes are not known yet (links made before core_0003, until shown once)."""
        t = blob_links
        q = (
            select(
                t.c.purpose,
                func.count().label("links"),
                func.count(distinct(t.c.sha256)).label("blobs"),
                func.count().filter(t.c.size.is_(None)).label("unknown_sizes"),
            )
            .group_by(t.c.purpose)
            .order_by(t.c.purpose)
        )
        # The size of each blob once per purpose (a blob linked twice for one purpose counts once).
        per_blob = select(t.c.purpose, t.c.sha256, func.max(t.c.size).label("size")).group_by(t.c.purpose, t.c.sha256)
        sub = per_blob.subquery()
        sizes = select(sub.c.purpose, func.coalesce(func.sum(sub.c.size), 0).label("bytes")).group_by(sub.c.purpose)
        with self.read_engine.connect() as conn:
            total = {r.purpose: int(r.bytes) for r in conn.execute(sizes)}
            return [
                {
                    "purpose": r.purpose,
                    "links": r.links,
                    "blobs": r.blobs,
                    "bytes": total.get(r.purpose, 0),
                    "unknown_sizes": r.unknown_sizes,
                }
                for r in conn.execute(q)
            ]

    def totals(self) -> dict[str, int]:
        """Distinct blobs and links over every purpose, and the blobs' total size (each blob once)."""
        t = blob_links
        sub = select(t.c.sha256, func.max(t.c.size).label("size")).group_by(t.c.sha256).subquery()
        with self.read_engine.connect() as conn:
            links = conn.execute(select(func.count()).select_from(t)).scalar_one()
            blobs, size = conn.execute(select(func.count(), func.coalesce(func.sum(sub.c.size), 0))).one()
        return {"links": int(links), "blobs": int(blobs), "bytes": int(size)}

    def page(self, text: str = "", purpose: str = "", offset: int = 0, limit: int = 50) -> tuple[int, list[Any]]:
        """(matching count, rows) of the links, newest first. ``text`` matches the start of the
        sha256 or a part of the object. Sizes not known yet are read from the store and kept."""
        t = blob_links
        where = []
        if purpose:
            where.append(t.c.purpose == purpose)
        if text:
            where.append(or_(t.c.sha256.startswith(text.lower()), t.c.object.contains(text, autoescape=True)))
        q = select(t).where(*where)
        with self.read_engine.connect() as conn:
            count = conn.execute(select(func.count()).select_from(q.subquery())).scalar_one()
            rows = list(
                conn.execute(q.order_by(t.c.created_at.desc(), t.c.sha256).offset(offset).limit(limit)).mappings()
            )
        out = [dict(r) for r in rows]
        missing = {r["sha256"] for r in out if r["size"] is None}
        if missing and self.blobs is not None:
            found: dict[str, Any] = {}
            for sha in missing:
                try:
                    ref = self.blobs.stat(sha)
                except BlobStoreUnavailable:
                    break  # the page still shows, without these sizes
                if ref is not None:
                    found[sha] = ref
            if found:
                with self.engine.begin() as conn:
                    for sha, ref in found.items():
                        conn.execute(
                            update(t)
                            .where(t.c.sha256 == sha, t.c.size.is_(None))
                            .values(size=ref.size, content_type=ref.content_type)
                        )
                for r in out:
                    if r["sha256"] in found:
                        r["size"], r["content_type"] = found[r["sha256"]].size, found[r["sha256"]].content_type
        return int(count), out
