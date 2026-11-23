"""Relation tuples ``object#relation@subject`` (entities-and-access.md, "Tuples").

Parsing is independent of the authorization model: :mod:`.model` checks that
a parsed tuple fits the org's model (known type, relation and subject kind).

Object types: the built-in ``org``, ``entity``, ``group`` and ``module`` take
the first segment (``org:self``, ``org:link:vendorB``, ``entity:8c0e``); every
other type is a module's and takes two (``tickets:queue:42`` is type
``tickets:queue``, id ``42``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from tgzr.orgs.contract.builtins.access import tuple_stream_id

__all__ = [
    "BUILTIN_OBJECT_TYPES",
    "EVERY_MEMBER",
    "ORG_SELF",
    "ObjectRef",
    "RelationTuple",
    "Subject",
    "TupleSyntaxError",
    "parse_object",
    "parse_subject",
    "make_tuple",
    "parse_tuple",
    "link_role_subject",
    "link_subject",
    "service_subject",
    "user_subject",
]

BUILTIN_OBJECT_TYPES = frozenset({"org", "entity", "group", "module"})
ORG_SELF = "org:self"
EVERY_MEMBER = "*"

_SEGMENT = re.compile(r"^[a-z][a-z0-9_]*$")
_RELATION = re.compile(r"^(?:[a-z][a-z0-9_]*:)?[a-z][a-z0-9_]*$")
_ID = re.compile(r"^[^\s#@]+$")

SubjectKind = Literal["user", "service", "link", "userset", "everyone"]
LINK_PREFIX = "org:link:"


class TupleSyntaxError(ValueError):
    """A tuple, object or subject that cannot be parsed. The message says how to write it."""


@dataclass(frozen=True, slots=True)
class ObjectRef:
    """An object: ``type`` (``entity``, ``org``, ``tickets:queue``) and ``id``."""

    type: str
    id: str

    def __str__(self) -> str:
        return f"{self.type}:{self.id}"


@dataclass(frozen=True, slots=True)
class Subject:
    """A tuple's subject. A userset has ``userset`` (its object) and ``relation``."""

    kind: SubjectKind
    value: str  # canonical text: ``user:iss|sub``, ``service:id``, ``*``, ``group:g#member``
    userset: ObjectRef | None = None
    relation: str | None = None

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class RelationTuple:
    object: ObjectRef
    relation: str
    subject: Subject

    def __str__(self) -> str:
        return f"{self.object}#{self.relation}@{self.subject}"

    @property
    def stream_id(self) -> str:
        """The ``access.Tuple`` stream id of this tuple."""
        return tuple_stream_id(str(self.object), self.relation, str(self.subject))

    def data(self) -> dict[str, str]:
        """The fields of ``access.Tuple.Written`` / ``Deleted``."""
        return {"object": str(self.object), "relation": self.relation, "subject": str(self.subject)}


def parse_object(text: str) -> ObjectRef:
    """``entity:8c0e`` -> ``ObjectRef("entity", "8c0e")``."""
    head, sep, rest = text.partition(":")
    if not sep or not _SEGMENT.match(head) or not rest:
        raise TupleSyntaxError(
            f"invalid object {text!r}: write '<type>:<id>', for example 'entity:8c0e', 'org:self' or 'group:artists'"
        )
    if head in BUILTIN_OBJECT_TYPES:
        type_, id_ = head, rest
    else:
        sub, sep, id_ = rest.partition(":")
        if not sep or not _SEGMENT.match(sub) or not id_:
            raise TupleSyntaxError(
                f"invalid object {text!r}: write a module's object '<ns>:<type>:<id>', for example 'tickets:queue:42' "
                f"(the built-in types are {sorted(BUILTIN_OBJECT_TYPES)})"
            )
        type_ = f"{head}:{sub}"
    if not _ID.match(id_):
        raise TupleSyntaxError(f"invalid object {text!r}: the id cannot hold spaces, '#' or '@'")
    return ObjectRef(type_, id_)


def parse_subject(text: str) -> Subject:
    """``user:<iss>|<sub>``, ``service:<id>``, ``*``, a linked org ``org:link:<id>``
    (cross-org.md) or a userset ``<object>#<relation>`` (``org:link:<id>#<group>``:
    the members of a linked org's group)."""
    if text == EVERY_MEMBER:
        return Subject("everyone", EVERY_MEMBER)
    if text.startswith("user:"):
        iss, sep, sub = text[5:].rpartition("|")
        if not sep or not iss or not sub or any(c.isspace() for c in text):
            raise TupleSyntaxError(
                f"invalid user subject {text!r}: write 'user:<issuer>|<subject>', "
                "for example 'user:https://id.example.net|4711'"
            )
        return Subject("user", text)
    if text.startswith("service:"):
        if not _ID.match(text[8:]):
            raise TupleSyntaxError(f"invalid service subject {text!r}: write 'service:<id>'")
        return Subject("service", text)
    if text.startswith(LINK_PREFIX) and "#" not in text:
        if not _ID.match(text[len(LINK_PREFIX) :]):
            raise TupleSyntaxError(f"invalid link subject {text!r}: write 'org:link:<link id>'")
        return Subject("link", text)
    obj, sep, relation = text.rpartition("#")
    if not sep or not _RELATION.match(relation):
        raise TupleSyntaxError(
            f"invalid subject {text!r}: write 'user:<issuer>|<subject>', 'service:<id>', '*' "
            "or a userset '<object>#<relation>' such as 'group:artists#member'"
        )
    ref = parse_object(obj)
    return Subject("userset", f"{ref}#{relation}", ref, relation)


def parse_tuple(text: str) -> RelationTuple:
    """``object#relation@subject``. The subject may itself hold a '#' (a userset)."""
    left, sep, subject = text.partition("@")
    obj, sep2, relation = left.partition("#")
    if not sep or not sep2:
        raise TupleSyntaxError(
            f"invalid tuple {text!r}: write 'object#relation@subject', for example 'entity:8c0e#editor@group:leads#member'"
        )
    return make_tuple(obj, relation, subject)


def make_tuple(object: str, relation: str, subject: str) -> RelationTuple:
    """A tuple from its three parts (as stored in ``access.Tuple`` events)."""
    if not _RELATION.match(relation):
        raise TupleSyntaxError(f"invalid relation {relation!r}: write a name such as 'viewer' or 'tickets:watcher'")
    return RelationTuple(parse_object(object), relation, parse_subject(subject))


def user_subject(issuer: str, subject: str) -> str:
    """``user:<issuer>|<subject>``: a person, as their IdP names them."""
    return f"user:{issuer}|{subject}"


def service_subject(service_id: str) -> str:
    """``service:<id>``: a service principal (V3-D12)."""
    return f"service:{service_id}"


def link_subject(link_id: str) -> str:
    """``org:link:<id>``: a linked org acting as an org (cross-org.md, the link principal)."""
    return f"{LINK_PREFIX}{link_id}"


def link_role_subject(link_id: str, remote_group: str) -> str:
    """``org:link:<id>#<group>``: the members of the linked org's group ``group`` (derived membership)."""
    return f"{LINK_PREFIX}{link_id}#{remote_group}"
