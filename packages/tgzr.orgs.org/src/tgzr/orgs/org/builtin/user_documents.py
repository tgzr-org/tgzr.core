"""Built-in ``user_documents`` module: documents a member's apps keep (D62).

A user document is a small JSON object an edge app keeps for its user (its
settings, a layout, the client's theme...). It is identified by
``(member, app, name)`` and belongs to that member alone. Edge clients work
on a local copy and sync it here, so the documents follow the member to
their other machines and clients.

* Each document is a ``user_documents.Document`` aggregate. Its id is derived
  from ``(member, app, name)``: two machines creating the same document
  collide (409) instead of making two.
* The aggregate version is the document's **revision**. ``replace`` and
  ``delete`` take the revision the caller last saw (``base_revision``) and are
  refused when the document moved on: the caller then takes the org's state.
* A deleted document keeps its aggregate, without content, and its revision
  goes on: the deletion is a revision the other machines sync, and a later
  ``replace`` brings the document back.
* Commands and queries are open to any member (``authenticated``): each one
  only ever reaches the caller's own documents. API tokens are not members
  and have no documents.
* The content is personal data (data subject: the member): encrypted in the
  log and erased with the member. Reading the events needs
  ``user_documents:admin``, because ``/events`` and ``/subscribe`` filter by
  aggregate type only, not by owner.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import JSON, Boolean, Column, DateTime, Index, Integer, MetaData, String, Table, insert, select, update
from tgzr.orgs.eventstore import AggregateNotFound
from tgzr.orgs.org.auth import AUTHENTICATED
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    Module,
    OrgAggregate,
    Projection,
    QueryCtx,
    StoredEvent,
    event,
)

NAMESPACE = "user_documents"
DOCUMENTS_PROJECTION = "user_documents.documents"
PERM_ADMIN = "user_documents:admin"

# App and document names: the edge clients' app-name pattern.
NAME_PATTERN = r"^[a-z][a-z0-9_-]{0,63}$"
NAME_RE = re.compile(NAME_PATTERN)

_ID_NAMESPACE = uuid.UUID("6f0f3a52-6a1b-4f0e-9a43-2d1c7c2b6d62")

# The schema version of this module's projection, not the package version.
module = Module(
    namespace=NAMESPACE,
    version="1.0.0",
    publisher="tgzr.orgs.org",
    description="Documents a member's edge apps keep, synced across their machines (built in)",
)


def document_id(owner: str, app: str, name: str) -> uuid.UUID:
    """The aggregate id of ``owner``'s document ``name`` of ``app``."""
    return uuid.uuid5(_ID_NAMESPACE, f"{owner}/{app}/{name}")


class Document(OrgAggregate):
    TOPIC = "user_documents.Document"

    class Created(OrgAggregate.Created):
        TOPIC = "user_documents.Document.Created"
        PERSONAL_FIELDS = ("content",)
        DATA_SUBJECT = "owner"
        owner: str  # the member id
        app_name: str  # the edge app ('app' is every event's calling application)
        name: str
        content: dict[str, Any]

    class Replaced(OrgAggregate.Event):
        TOPIC = "user_documents.Document.Replaced"
        PERSONAL_FIELDS = ("content",)
        DATA_SUBJECT = "owner"
        owner: str
        content: dict[str, Any]

    class Deleted(OrgAggregate.Event):
        TOPIC = "user_documents.Document.Deleted"

    @staticmethod
    def create_id(owner: str, app_name: str, name: str) -> uuid.UUID:
        return document_id(owner, app_name, name)

    @event(Created)
    def __init__(self, owner: str, app_name: str, name: str, content: dict[str, Any]) -> None:
        self.owner = owner
        self.app_name = app_name
        self.name = name
        self.content: dict[str, Any] | None = content
        self.deleted = False

    @event(Replaced)
    def _replace(self, owner: str, content: dict[str, Any]) -> None:
        self.content = content
        self.deleted = False

    @event(Deleted)
    def _delete(self) -> None:
        self.content = None
        self.deleted = True


module.aggregate(Document, read_permission=PERM_ADMIN)


# -- commands ---------------------------------------------------------------------


class CreateDocument(BaseModel):
    app: str = Field(pattern=NAME_PATTERN, description="The edge app the document belongs to")
    name: str = Field(pattern=NAME_PATTERN, description="The document's name, unique within the app")
    content: dict[str, Any]


class ReplaceDocument(BaseModel):
    base_revision: int = Field(ge=1, description="The revision this change is based on")
    content: dict[str, Any]


class DeleteDocument(BaseModel):
    base_revision: int = Field(ge=1, description="The revision this deletion is based on")


def _member_id(ctx: CommandCtx | QueryCtx) -> str:
    p = ctx.principal
    record = ctx.module.org.member_book.by_identity(p.issuer, p.subject)
    if record is None:
        raise CommandRejected("user documents belong to org members, and this caller is not one")
    return record.id


def _check_size(ctx: CommandCtx, content: dict[str, Any]) -> None:
    limit = ctx.module.org.settings.user_document_max_bytes
    size = len(json.dumps(content, separators=(",", ":"), ensure_ascii=False).encode())
    if size > limit:
        raise CommandRejected(f"the document is {size} bytes, more than the {limit} allowed")


def _check_mine(ctx: CommandCtx, doc: Document, base_revision: int) -> str:
    owner = _member_id(ctx)
    if doc.owner != owner:
        # The same answer as for an id that does not exist.
        raise AggregateNotFound(str(doc.id))
    if base_revision != doc.version:
        raise CommandRejected(
            f"stale revision: the document is at revision {doc.version}, this change is based on {base_revision}"
        )
    return owner


@module.command(Document, "create", permission=AUTHENTICATED, creates=True)
def create(ctx: CommandCtx, payload: CreateDocument) -> Document:
    """Store a new document of the caller (revision 1). Refused with 409 when
    the caller already has (or had) a document of that app and name: use
    ``replace``."""
    _check_size(ctx, payload.content)
    return Document(owner=_member_id(ctx), app_name=payload.app, name=payload.name, content=payload.content)


@module.command(Document, "replace", permission=AUTHENTICATED)
def replace(ctx: CommandCtx, doc: Document, payload: ReplaceDocument) -> None:
    """Replace the content of one of the caller's documents (also brings a
    deleted one back). Always makes a new revision: ``base_revision`` + 1."""
    owner = _check_mine(ctx, doc, payload.base_revision)
    _check_size(ctx, payload.content)
    doc._replace(owner=owner, content=payload.content)


@module.command(Document, "delete", permission=AUTHENTICATED)
def delete_document(ctx: CommandCtx, doc: Document, payload: DeleteDocument) -> None:
    """Delete one of the caller's documents. A new revision (``base_revision``
    + 1), unless the document is already deleted."""
    _check_mine(ctx, doc, payload.base_revision)
    if not doc.deleted:
        doc._delete()


# -- projection -------------------------------------------------------------------

documents_md = MetaData()
user_documents = Table(
    "user_documents_documents",
    documents_md,
    Column("id", String(36), primary_key=True),
    Column("owner", String(64), nullable=False),
    Column("app", String(64), nullable=False),
    Column("name", String(64), nullable=False),
    Column("revision", Integer, nullable=False),
    Column("deleted", Boolean, nullable=False),
    Column("content", JSON, nullable=True),  # null once deleted, or erased
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Index("ix_user_documents_owner", "owner", "app", "name", unique=True),
)


class DocumentsProjection(Projection):
    name = DOCUMENTS_PROJECTION
    metadata = documents_md
    holds_personal_data = True

    def handle(self, conn, ev: StoredEvent) -> None:
        t = user_documents
        head = {"revision": ev.aggregate_version, "updated_at": ev.timestamp}
        match ev.event_type:
            case "user_documents.Document.Created":
                conn.execute(
                    insert(t).values(
                        id=ev.aggregate_id,
                        owner=ev.data["owner"],
                        app=ev.data["app_name"],
                        name=ev.data["name"],
                        deleted=False,
                        content=ev.data.get("content"),
                        **head,
                    )
                )
            case "user_documents.Document.Replaced":
                conn.execute(
                    update(t)
                    .where(t.c.id == ev.aggregate_id)
                    .values(deleted=False, content=ev.data.get("content"), **head)
                )
            case "user_documents.Document.Deleted":
                conn.execute(update(t).where(t.c.id == ev.aggregate_id).values(deleted=True, content=None, **head))


module.projection(DocumentsProjection())


# -- queries ----------------------------------------------------------------------


class DocumentHead(BaseModel):
    id: str
    app: str
    name: str
    revision: int
    deleted: bool
    updated_at: datetime


class DocumentBody(DocumentHead):
    content: dict[str, Any] | None  # None when deleted (or erased)


class ListParams(BaseModel):
    app: str | None = Field(default=None, pattern=NAME_PATTERN, description="Only this app's documents")


class GetParams(BaseModel):
    id: str = Field(min_length=1, max_length=36)


@module.query("list", permission=AUTHENTICATED)
def list_documents(ctx: QueryCtx, params: ListParams) -> list[DocumentHead]:
    """The caller's documents, deleted ones included, without their content."""
    t = user_documents
    q = select(t.c.id, t.c.app, t.c.name, t.c.revision, t.c.deleted, t.c.updated_at).where(t.c.owner == _member_id(ctx))
    if params.app:
        q = q.where(t.c.app == params.app)
    return [DocumentHead.model_validate(r._mapping) for r in ctx.conn.execute(q.order_by(t.c.app, t.c.name))]


@module.query("get", permission=AUTHENTICATED)
def get_document(ctx: QueryCtx, params: GetParams) -> DocumentBody:
    """One of the caller's documents, with its content."""
    t = user_documents
    row = ctx.conn.execute(select(t).where(t.c.id == params.id, t.c.owner == _member_id(ctx))).first()
    if row is None:
        raise AggregateNotFound(params.id)
    return DocumentBody.model_validate(row._mapping)
