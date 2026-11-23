"""Relation-based access (V3-D16) and its closure index (V3-D17).

- :mod:`.model`: the authorization model as data, and permission bindings;
- :mod:`.tuples`: ``object#relation@subject`` parsing and formatting;
- :mod:`.closure`: the ``access.closure`` projection and :class:`AccessIndex`
  (subject sets, ``check``, ``visible``, ``who``);
- :mod:`.reference`: the recursive-CTE reference implementation (tests only).

The org integrates it: the buses call :meth:`AccessIndex.check` with the
spec's ``on=`` object, queries filter rows with :meth:`AccessIndex.visible`.
"""

from __future__ import annotations

from .closure import (
    ACCESS_EVENT_TYPES,
    CLOSURE_PROJECTION,
    ENTITIES_ANCESTORS,
    AccessClosure,
    AccessClosureProjection,
    AccessIndex,
    Decision,
    access_md,
    create_access_tables,
    principal_subjects,
)
from .model import BUILTIN_MODEL, AccessModelError, AuthorizationModel, Bindings, ObjectTypeDef, RelationDef
from .tuples import (
    ORG_SELF,
    ObjectRef,
    RelationTuple,
    Subject,
    TupleSyntaxError,
    make_tuple,
    parse_object,
    parse_subject,
    parse_tuple,
    service_subject,
    user_subject,
)

__all__ = [
    "ACCESS_EVENT_TYPES",
    "BUILTIN_MODEL",
    "CLOSURE_PROJECTION",
    "ENTITIES_ANCESTORS",
    "ORG_SELF",
    "AccessClosure",
    "AccessClosureProjection",
    "AccessIndex",
    "AccessModelError",
    "AuthorizationModel",
    "Bindings",
    "Decision",
    "ObjectRef",
    "ObjectTypeDef",
    "RelationDef",
    "RelationTuple",
    "Subject",
    "TupleSyntaxError",
    "access_md",
    "create_access_tables",
    "make_tuple",
    "parse_object",
    "parse_subject",
    "parse_tuple",
    "principal_subjects",
    "service_subject",
    "user_subject",
]
