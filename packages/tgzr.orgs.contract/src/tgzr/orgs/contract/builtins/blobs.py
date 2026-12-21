"""The ``org`` builtin's blob views (read-only): the blob store and the blob links (V3-D79).

Both need ``org:blobs:read`` (which also lets its holder download any blob). The admin UI's
and the Manage app's Blobs pages show them.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field
from tgzr.orgs.contract.refs import NoParams, QueryRef

__all__ = [
    "BlobLinkRow",
    "BlobLinksPage",
    "BlobLinksParams",
    "BlobPurposeRow",
    "BlobStoreInfo",
    "blob_links",
    "blob_store",
]


class BlobPurposeRow(BaseModel):
    """A declared purpose (``<namespace>.<name>``) and what is linked for it."""

    purpose: str
    declared: bool = Field(description="False: links left by a module that is not installed anymore")
    write: str = ""
    read: str = ""
    links: int = 0
    blobs: int = 0
    bytes: int = 0
    unknown_sizes: int = Field(0, description="Links whose blob size is not known yet")


class BlobStoreInfo(BaseModel):
    backend: str = Field(description="none, local or s3")
    settings: dict[str, str] = Field(default_factory=dict, description="What to show admins: never a secret")
    max_blob_bytes: int = 0
    reachable: bool = False
    error: str = ""
    links: int = 0
    blobs: int = Field(0, description="Distinct linked blobs")
    bytes: int = Field(0, description="Total size of the linked blobs, each counted once")
    purposes: list[BlobPurposeRow] = Field(default_factory=list)


class BlobLinksParams(BaseModel):
    text: str = Field("", max_length=400, description="The start of a sha256, or a part of an object")
    purpose: str = Field("", max_length=200)
    offset: int = Field(0, ge=0)
    limit: int = Field(50, ge=1, le=200)


class BlobLinkRow(BaseModel):
    sha256: str
    purpose: str
    object: str
    uploader: str
    uploader_name: str = ""
    created_at: datetime
    size: int | None = None
    content_type: str | None = None


class BlobLinksPage(BaseModel):
    total: int
    rows: list[BlobLinkRow]


blob_store = QueryRef[NoParams, BlobStoreInfo]("org.blob_store")
blob_links = QueryRef[BlobLinksParams, BlobLinksPage]("org.blob_links")
