"""The ``user_documents`` builtin's contract (D62): a member's app documents.

Each command and query only ever reaches the caller's own documents; their
events carry the access object ``user:<member id>``, so the event stream
delivers them to their owner only.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field
from tgzr.orgs.contract.refs import CommandRef, QueryRef

__all__ = [
    "NAME_PATTERN",
    "CreateDocument",
    "DeleteDocument",
    "DocumentBody",
    "DocumentHead",
    "GetParams",
    "ListParams",
    "ReplaceDocument",
    "create_document",
    "delete_document",
    "get_document",
    "list_documents",
    "replace_document",
]

# App and document names: the edge clients' app-name pattern.
NAME_PATTERN = r"^[a-z][a-z0-9_-]{0,63}$"


class CreateDocument(BaseModel):
    app: str = Field(pattern=NAME_PATTERN, description="The edge app the document belongs to")
    name: str = Field(pattern=NAME_PATTERN, description="The document's name, unique within the app")
    content: dict[str, Any]


class ReplaceDocument(BaseModel):
    base_revision: int = Field(ge=1, description="The revision this change is based on")
    content: dict[str, Any]


class DeleteDocument(BaseModel):
    base_revision: int = Field(ge=1, description="The revision this deletion is based on")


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


create_document = CommandRef[CreateDocument]("user_documents.Document.create", creates=True)
replace_document = CommandRef[ReplaceDocument]("user_documents.Document.replace")
delete_document = CommandRef[DeleteDocument]("user_documents.Document.delete")
list_documents = QueryRef[ListParams, list[DocumentHead]]("user_documents.list")
get_document = QueryRef[GetParams, DocumentBody]("user_documents.get")
