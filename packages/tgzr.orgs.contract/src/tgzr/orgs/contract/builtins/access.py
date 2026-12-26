"""The ``access`` builtin's contract (V3-D16, V3-D17; entities-and-access.md).

Access is a set of relation tuples ``object#relation@subject``::

    entity:8c0e#editor@user:https://id.public.tgzr.net/auth/v1/|4711
    entity:8c0e#viewer@group:compositors#member
    org:self#admin@group:admins#member
    group:compositors#member@user:https://id.public.tgzr.net/auth/v1/|4712
    org:self#member@*

- **Objects:** ``org:self``, ``entity:<id>``, ``group:<id>``, ``module:<ns>``, ``secret:<id>`` and
  module-defined types (``<ns>:<type>:<id>``).
- **Subjects:** ``user:<issuer>|<subject>``, ``service:<client id>``, a linked org acting
  as an org ``org:link:<id>`` (cross-org.md; no cross-org usersets, V3-D38), a
  userset ``<object>#<relation>``, or ``*`` (every member; on ``org:self#member`` only).

Each tuple is an ``access.Tuple`` aggregate whose stream id is derived from the
tuple (:func:`tuple_stream_id`), so writing and deleting the same tuple use one
stream. The access object of its events is the tuple's object: only people who
can see the object see who has access to it.

Permissions (``ns:action``) are bound to relations per object type by the
modules that declare them; an org admin overrides a binding with
``access.Binding.Set`` (stream id :func:`binding_stream_id`).
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field
from tgzr.orgs.contract.events import DomainEvent
from tgzr.orgs.contract.refs import CommandRef, NoParams, QueryRef

__all__ = [
    "OBJECT_PATTERN",
    "PERMISSION_PATTERN",
    "RELATION_PATTERN",
    "SUBJECT_PATTERN",
    "BindingReset",
    "BindingSet",
    "CheckParams",
    "CheckResult",
    "Grant",
    "Holder",
    "OrgRelationRow",
    "PermissionGrant",
    "PermissionRow",
    "ResetBinding",
    "Revoke",
    "SetBinding",
    "TupleDeleted",
    "TupleWritten",
    "WhoParams",
    "binding_stream_id",
    "check",
    "format_tuple",
    "grant",
    "reset_binding",
    "revoke",
    "set_binding",
    "tuple_stream_id",
    "org_relations",
    "permissions",
    "who",
]

# ``<type>:<id>`` (``org:self``, ``entity:8c0e``, ``tickets:queue:42``): no space, '#' or '@'.
OBJECT_PATTERN = r"^[a-z][a-z0-9_]*:[^\s#@]+$"
# ``viewer``, or a module's relation ``tickets:watcher``.
RELATION_PATTERN = r"^(?:[a-z][a-z0-9_]*:)?[a-z][a-z0-9_]*$"
# ``user:<iss>|<sub>``, ``service:<client id>``, ``*``, a linked org ``org:link:<id>`` or a
# userset ``<object>#<relation>`` (the model refuses ``org:link:<id>#<group>``, V3-D38).
SUBJECT_PATTERN = r"^(?:\*|user:\S+\|\S+|service:\S+|org:link:[^\s#@]+|[a-z][a-z0-9_]*:[^\s#@]+#(?:[a-z][a-z0-9_]*:)?[a-z][a-z0-9_]*)$"
PERMISSION_PATTERN = r"^[a-z][a-z0-9_]*:[a-z0-9_*][a-z0-9_.*-]*$"

# uuid5 namespaces: stream ids derived from what the aggregate is about.
_TUPLE_NS = uuid.UUID("5b0e7a52-3c1f-4d8e-9a1b-7d0c2f6e4a10")
_BINDING_NS = uuid.UUID("c3f1d2e4-8a7b-4c6d-9e0f-1a2b3c4d5e6f")


def format_tuple(object: str, relation: str, subject: str) -> str:
    """``object#relation@subject``."""
    return f"{object}#{relation}@{subject}"


def tuple_stream_id(object: str, relation: str, subject: str) -> str:
    """The ``access.Tuple`` stream id of a tuple (deterministic: a uuid5 of the tuple)."""
    return str(uuid.uuid5(_TUPLE_NS, format_tuple(object, relation, subject)))


def binding_stream_id(permission: str) -> str:
    """The ``access.Binding`` stream id of a permission's binding override."""
    return str(uuid.uuid5(_BINDING_NS, permission))


# -- events ------------------------------------------------------------------------------


class TupleWritten(DomainEvent):
    """A relation tuple was written (``access.grant``)."""

    TOPIC = "access.Tuple.Written"
    object: str
    relation: str
    subject: str


class TupleDeleted(DomainEvent):
    """A relation tuple was deleted (``access.revoke``)."""

    TOPIC = "access.Tuple.Deleted"
    object: str
    relation: str
    subject: str


class BindingSet(DomainEvent):
    """An admin override: ``permission`` is granted by these relations per object type
    (it replaces every binding the declaring module gave this permission)."""

    TOPIC = "access.Binding.Set"
    permission: str
    bindings: dict[str, list[str]]  # object type -> relations


class BindingReset(DomainEvent):
    """The override is removed: the declaring module's binding applies again."""

    TOPIC = "access.Binding.Reset"
    permission: str


# -- commands ----------------------------------------------------------------------------


class Grant(BaseModel):
    object: str = Field(pattern=OBJECT_PATTERN, max_length=300, examples=["entity:8c0e"])
    relation: str = Field(pattern=RELATION_PATTERN, max_length=100, examples=["editor"])
    subject: str = Field(pattern=SUBJECT_PATTERN, max_length=600, examples=["group:compositors#member"])


class Revoke(BaseModel):
    object: str = Field(pattern=OBJECT_PATTERN, max_length=300)
    relation: str = Field(pattern=RELATION_PATTERN, max_length=100)
    subject: str = Field(pattern=SUBJECT_PATTERN, max_length=600)


class SetBinding(BaseModel):
    permission: str = Field(pattern=PERMISSION_PATTERN, max_length=200, examples=["tasks:write"])
    bindings: dict[str, list[str]] = Field(
        description="Object type -> the relations granting the permission on it",
        examples=[{"entity": ["contributor"], "org": ["admin"]}],
    )


class ResetBinding(BaseModel):
    permission: str = Field(pattern=PERMISSION_PATTERN, max_length=200)


# The stream id of every access command is derived from its payload
# (tuple_stream_id / binding_stream_id), so clients send no aggregate_id.
grant = CommandRef[Grant]("access.Tuple.grant", creates=True)
revoke = CommandRef[Revoke]("access.Tuple.revoke", creates=True)
set_binding = CommandRef[SetBinding]("access.Binding.set", creates=True)
reset_binding = CommandRef[ResetBinding]("access.Binding.reset", creates=True)

# -- queries -----------------------------------------------------------------------------


class CheckParams(BaseModel):
    permission: str = Field(pattern=PERMISSION_PATTERN, max_length=200)
    object: str = Field(default="org:self", pattern=OBJECT_PATTERN, max_length=300)


class CheckResult(BaseModel):
    allowed: bool
    reason: str  # written for a person


class WhoParams(BaseModel):
    object: str = Field(pattern=OBJECT_PATTERN, max_length=300)


class Holder(BaseModel):
    """One tuple giving a subject access to the object asked about."""

    subject: str
    relation: str  # the tuple's relation
    object: str  # the tuple's object: the object asked about, or one of its ancestors
    inherited_from: str | None = None  # the ancestor the access comes from; None: direct
    relations: list[str] = Field(default_factory=list[str])  # what it gives on the object asked about


class PermissionGrant(BaseModel):
    permission: str
    overridden: bool = False  # the binding in force is an admin override (access.Binding.Set)


class OrgRelationRow(BaseModel):
    """A relation on ``org:self`` (V3-D84): built in, declared by a module, or named by tuples of
    a module no longer installed (``installed`` False: its tuples grant nothing)."""

    relation: str  # "admin", "member", "storage:manager"...
    title: str
    description: str = ""
    module: str  # "org" for the built-in ones
    installed: bool = True
    permissions: list[PermissionGrant] = Field(default_factory=list[PermissionGrant])  # granted on org:self
    holders: list[str] = Field(default_factory=list[str])  # the tuples' subjects


class PermissionRow(BaseModel):
    """For each permission, the relations that grant it on ``org`` and on ``entity``."""

    permission: str
    module: str
    org: list[str] = Field(default_factory=list[str])
    entity: list[str] = Field(default_factory=list[str])
    overridden: bool = False


check = QueryRef[CheckParams, CheckResult]("access.check")
who = QueryRef[WhoParams, list[Holder]]("access.who")
org_relations = QueryRef[NoParams, list[OrgRelationRow]]("access.org_relations")
permissions = QueryRef[NoParams, list[PermissionRow]]("access.permissions")
