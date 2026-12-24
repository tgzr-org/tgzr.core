"""The authorization model as data (entities-and-access.md, "The authorization model").

The org's model is configuration, the equivalent of a Zanzibar namespace
config: per object type, its relations, each with

- ``types``: what a tuple's subject may be (``user``, ``service``, ``userset``,
  ``*``; for ``parent``: object types);
- ``includes``: computed usersets (every editor is a contributor);
- ``inherit_from: parent``: tuple-to-userset through the entity tree (a viewer
  of a project is a viewer of everything under it).

:data:`BUILTIN_MODEL` is the spec's model. Modules add relations for their own
object types (named ``<ns>:<type>``) or add relations named ``<ns>:<name>`` to
the built-in types, with :meth:`AuthorizationModel.extend`.

:class:`Bindings` maps a module permission (``ns:action``) to the relations
granting it per object type, with admin overrides (``access.Binding.Set``). A
binding of a type other than ``org`` may also name org relations
(``org:self#storage:manager``): their holders have the permission on every
object of that type.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from .tuples import EVERY_MEMBER, ORG_SELF, RelationTuple

__all__ = [
    "BUILTIN_MODEL",
    "ORG_RELATION_PREFIX",
    "PARENT",
    "SUBJECT_KINDS",
    "AccessModelError",
    "AuthorizationModel",
    "Bindings",
    "ObjectTypeDef",
    "RelationDef",
]

PARENT = "parent"
SUBJECT_KINDS = frozenset({"user", "service", "link", "userset", EVERY_MEMBER})
_RELATION = re.compile(r"^(?:[a-z][a-z0-9_]*:)?[a-z][a-z0-9_]*$")
_BUILTIN_TYPE = re.compile(r"^[a-z][a-z0-9_]*$")
_MODULE_TYPE = re.compile(r"^[a-z][a-z0-9_]*:[a-z][a-z0-9_]*$")

ORG_RELATION_PREFIX = f"{ORG_SELF}#"  # a binding naming an org relation: org:self#<relation>

# A max depth of None: the relation reaches through any number of ancestors.
Reach = dict[str, int | None]


class AccessModelError(ValueError):
    """The model, a binding or a tuple does not fit. The message says what to change."""


class RelationDef(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    types: list[str] = Field(default_factory=list[str])
    includes: list[str] = Field(default_factory=list[str])
    inherit_from: str | None = None


class ObjectTypeDef(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    relations: dict[str, RelationDef]
    # The type's objects form the entity tree: ``inherit_from: parent`` reads entities.ancestors.
    tree: bool = False


class AuthorizationModel(BaseModel):
    """Object types and their relations. Validated on construction."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    types: dict[str, ObjectTypeDef]

    _reach: dict[tuple[str, str], Reach] = PrivateAttr(default_factory=dict[tuple[str, str], Reach])

    # -- validation ----------------------------------------------------------------------

    def __init__(self, **data: Any) -> None:
        super().__init__(**data)
        self._validate()

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> AuthorizationModel:
        """A model from its configuration form (the spec's YAML): ``{"entity": {"relations": {...}}}``."""
        return cls(types=dict(config))

    def _validate(self) -> None:
        problems: list[str] = []
        for tname, tdef in self.types.items():
            if not (_BUILTIN_TYPE.match(tname) or _MODULE_TYPE.match(tname)):
                problems.append(f"type {tname!r}: write a name like 'entity' or, for a module's type, 'tickets:queue'")
            for rname, rdef in tdef.relations.items():
                where = f"{tname}#{rname}"
                if not _RELATION.match(rname):
                    problems.append(f"{where}: write the relation name like 'viewer' or 'tickets:watcher'")
                if rname == PARENT:
                    if not tdef.tree:
                        problems.append(f"{where}: only a tree type (entity) has a parent")
                    for t in rdef.types:
                        if t not in self.types:
                            problems.append(f"{where}: unknown parent type {t!r}")
                    if rdef.includes or rdef.inherit_from:
                        problems.append(f"{where}: the parent relation takes neither includes nor inherit_from")
                    continue
                for t in rdef.types:
                    if t not in SUBJECT_KINDS:
                        problems.append(f"{where}: unknown subject type {t!r}, use {sorted(SUBJECT_KINDS)}")
                for inc in rdef.includes:
                    if inc not in tdef.relations or inc == PARENT:
                        problems.append(f"{where}: includes {inc!r}, which is not a relation of {tname}")
                if rdef.inherit_from is not None:
                    if rdef.inherit_from != PARENT:
                        problems.append(f"{where}: inherit_from must be 'parent' (the only tuple-to-userset)")
                    elif not tdef.tree or PARENT not in tdef.relations:
                        problems.append(f"{where}: inherit_from: parent needs a tree type with a parent relation")
            cycle = _include_cycle(tdef)
            if cycle:
                problems.append(f"{tname}: includes form a cycle: {' -> '.join(cycle)}")
        if problems:
            raise AccessModelError("invalid authorization model:\n- " + "\n- ".join(problems))

    # -- reading -------------------------------------------------------------------------

    def object_type(self, name: str) -> ObjectTypeDef:
        try:
            return self.types[name]
        except KeyError:
            raise AccessModelError(
                f"unknown object type {name!r}: the model knows {sorted(self.types)} "
                "(a module declares its own types with AuthorizationModel.extend)"
            ) from None

    def relation(self, type_name: str, relation: str) -> RelationDef:
        tdef = self.object_type(type_name)
        try:
            return tdef.relations[relation]
        except KeyError:
            raise AccessModelError(
                f"{type_name} has no relation {relation!r}: use one of {sorted(tdef.relations)}"
            ) from None

    def relations_of(self, type_name: str) -> list[str]:
        """The relations a tuple may hold on this type (``parent`` comes from the tree)."""
        return sorted(r for r in self.object_type(type_name).relations if r != PARENT)

    def tree_types(self) -> list[str]:
        return sorted(t for t, d in self.types.items() if d.tree)

    def includes_closure(self, type_name: str, relation: str) -> frozenset[str]:
        """``relation`` and every relation it includes, transitively."""
        tdef = self.object_type(type_name)
        seen = {relation}
        todo = [relation]
        while todo:
            for inc in tdef.relations[todo.pop()].includes:
                if inc not in seen:
                    seen.add(inc)
                    todo.append(inc)
        return frozenset(seen)

    def reach(self, type_name: str, relation: str) -> Reach:
        """Which tuple relations, on the object or an ancestor at depth ``d``, give
        ``relation`` on the object: ``{tuple relation: max depth (None: any)}``.

        ``Reach(R, 0)`` is ``R``'s includes closure; ``Reach(R, d+1)`` is the
        includes closure of the relations of ``Reach(R, d)`` that inherit from
        the parent. The sequence only shrinks, so it is stable after at most as
        many steps as there are relations: members of the stable set reach any
        depth, the others up to the last depth they appear at.
        """
        key = (type_name, relation)
        cached = self._reach.get(key)
        if cached is not None:
            return cached
        tdef = self.object_type(type_name)
        self.relation(type_name, relation)
        level = self.includes_closure(type_name, relation)
        out: Reach = dict.fromkeys(level, 0)
        if tdef.tree:
            depth = 0
            while level:
                inheriting = [r for r in level if tdef.relations[r].inherit_from == PARENT]
                found: set[str] = set()
                for r in inheriting:
                    found |= self.includes_closure(type_name, r)
                nxt = frozenset(found)
                if nxt == level:
                    for r in level:
                        out[r] = None
                    break
                depth += 1
                for r in nxt:
                    out[r] = depth
                level = nxt
        self._reach[key] = out
        return out

    def inherited_sources(self, type_name: str, relation: str) -> frozenset[str]:
        """The relations of the parent that give ``relation`` on a child:
        ``{X in includes_closure(relation) : X inherits from parent}``."""
        tdef = self.object_type(type_name)
        return frozenset(
            r for r in self.includes_closure(type_name, relation) if tdef.relations[r].inherit_from == PARENT
        )

    def granted_by(self, type_name: str, tuple_relation: str, depth: int) -> list[str]:
        """The relations a tuple with ``tuple_relation`` on an ancestor at ``depth``
        (0: the object itself) gives on the object."""
        out: list[str] = []
        for rel in self.relations_of(type_name):
            reach = self.reach(type_name, rel)
            if tuple_relation in reach:
                max_depth = reach[tuple_relation]
                if max_depth is None or depth <= max_depth:
                    out.append(rel)
        return out

    # -- tuples --------------------------------------------------------------------------

    def validate_tuple(self, t: RelationTuple) -> None:
        """Raise :class:`AccessModelError` unless ``t`` may be written."""
        rdef = self.relation(t.object.type, t.relation)
        if t.relation == PARENT:
            raise AccessModelError(
                f"{t}: the parent relation is written by entities.Entity.Created and Moved, not by a grant"
            )
        kind = t.subject.kind
        if kind == "everyone":
            if EVERY_MEMBER not in rdef.types or str(t.object) != ORG_SELF:
                raise AccessModelError(f"{t}: '*' (every member) is only allowed on org:self#member")
            return
        if kind not in rdef.types:
            raise AccessModelError(
                f"{t}: {t.object.type}#{t.relation} takes subjects of type {sorted(rdef.types)}, not a {kind}"
            )
        if kind == "userset":
            assert t.subject.userset is not None and t.subject.relation is not None
            us = t.subject.userset
            if us.type == "org" and us.id.startswith("link:"):
                raise AccessModelError(
                    f"{t}: a linked org has no members in this org (V3-D38): invite the people, or grant "
                    "the linked org itself (org:link:<id>)"
                )
            self.relation(us.type, t.subject.relation)
            if t.subject.relation == PARENT:
                raise AccessModelError(f"{t}: a userset cannot name the parent relation")

    # -- extension -----------------------------------------------------------------------

    def extend(
        self,
        namespace: str,
        types: Mapping[str, ObjectTypeDef] | None = None,
        relations: Mapping[str, Mapping[str, RelationDef]] | None = None,
    ) -> AuthorizationModel:
        """A new model with a module's object types (named ``<namespace>:<type>``) and
        relations it adds to existing types (named ``<namespace>:<relation>``)."""
        new_types: dict[str, ObjectTypeDef] = dict(self.types)
        for name, tdef in (types or {}).items():
            if not name.startswith(f"{namespace}:"):
                raise AccessModelError(f"module {namespace!r} declares type {name!r}: name it '{namespace}:<type>'")
            if name in new_types:
                raise AccessModelError(f"type {name!r} is already declared")
            new_types[name] = tdef
        for type_name, rels in (relations or {}).items():
            base = new_types.get(type_name)
            if base is None:
                raise AccessModelError(f"module {namespace!r} adds relations to unknown type {type_name!r}")
            merged = dict(base.relations)
            for rname, rdef in rels.items():
                if not rname.startswith(f"{namespace}:"):
                    raise AccessModelError(
                        f"module {namespace!r} adds relation {rname!r} to {type_name}: name it '{namespace}:<relation>'"
                    )
                if rname in merged:
                    raise AccessModelError(f"{type_name} already has a relation {rname!r}")
                merged[rname] = rdef
            new_types[type_name] = ObjectTypeDef(relations=merged, tree=base.tree)
        return AuthorizationModel(types=new_types)


def _include_cycle(tdef: ObjectTypeDef) -> list[str] | None:
    state: dict[str, int] = {}  # 1: on the stack, 2: done
    stack: list[str] = []

    def visit(r: str) -> list[str] | None:
        state[r] = 1
        stack.append(r)
        for inc in tdef.relations[r].includes if r in tdef.relations else []:
            if state.get(inc) == 1:
                return [*stack[stack.index(inc) :], inc]
            if inc not in state:
                found = visit(inc)
                if found:
                    return found
        stack.pop()
        state[r] = 2
        return None

    for r in tdef.relations:
        if r not in state:
            found = visit(r)
            if found:
                return found
    return None


# ``link``: a linked org acting as an org (``org:link:<id>``, cross-org.md).
_PRINCIPALS = ["user", "service", "link", "userset"]


def _rel(**kw: Any) -> RelationDef:
    return RelationDef(**kw)


BUILTIN_MODEL = AuthorizationModel(
    types={
        "entity": ObjectTypeDef(
            tree=True,
            relations={
                PARENT: _rel(types=["entity", "org"]),
                "owner": _rel(types=_PRINCIPALS),
                "manager": _rel(types=_PRINCIPALS, includes=["owner"], inherit_from=PARENT),
                "editor": _rel(types=_PRINCIPALS, includes=["manager"], inherit_from=PARENT),
                "contributor": _rel(types=_PRINCIPALS, includes=["editor"], inherit_from=PARENT),
                "viewer": _rel(types=_PRINCIPALS, includes=["contributor"], inherit_from=PARENT),
            },
        ),
        "org": ObjectTypeDef(
            relations={
                "admin": _rel(types=_PRINCIPALS),
                # A service is a member only by an explicit tuple: "*" means every member user.
                "member": _rel(types=["user", "service", "userset", EVERY_MEMBER], includes=["admin"]),
                "reactor": _rel(types=["service"]),
                # V3-D55: may enroll machines that run the reactors declared placement: lan.
                "reactor_host": _rel(types=_PRINCIPALS),
            },
        ),
        "group": ObjectTypeDef(
            relations={
                # Nesting: group:leads#member@group:supervisors#member.
                "member": _rel(types=_PRINCIPALS),
            },
        ),
        # V3-D62: who may read a secret's value (secrets:reveal), granted per secret.
        "secret": ObjectTypeDef(
            relations={
                "user": _rel(types=_PRINCIPALS),
            },
        ),
    }
)


# -- bindings ----------------------------------------------------------------------------


def _relations(value: str | Sequence[str]) -> tuple[str, ...]:
    return (value,) if isinstance(value, str) else tuple(value)


class Bindings:
    """Permission -> object type -> the relations granting it.

    ``declared`` comes from the modules (``Module(permissions={"tasks:read":
    {"entity": "viewer", "org": "member"}})``), ``overrides`` from
    ``access.Binding.Set`` events: an override replaces every binding of its
    permission. ``org:self#admin`` grants every permission regardless (the
    index applies it, not the bindings).
    """

    def __init__(
        self,
        declared: Mapping[str, Mapping[str, str | Sequence[str]]] | None = None,
        overrides: Mapping[str, Mapping[str, str | Sequence[str]]] | None = None,
    ) -> None:
        self._declared = {p: {t: _relations(r) for t, r in b.items()} for p, b in (declared or {}).items()}
        self._overrides = {p: {t: _relations(r) for t, r in b.items()} for p, b in (overrides or {}).items()}

    def effective(self, permission: str) -> dict[str, tuple[str, ...]]:
        """The bindings in force for ``permission`` (the override if any)."""
        if permission in self._overrides:
            return dict(self._overrides[permission])
        return dict(self._declared.get(permission, {}))

    def relations_for(self, permission: str, object_type: str) -> tuple[str, ...]:
        """The relations of ``object_type`` granting ``permission`` on its objects (may be empty)."""
        return tuple(
            r for r in self.effective(permission).get(object_type, ()) if not r.startswith(ORG_RELATION_PREFIX)
        )

    def org_relations_for(self, permission: str, object_type: str) -> tuple[str, ...]:
        """The org relations (``org:self#<relation>`` in the binding) granting ``permission``
        on every object of ``object_type``, without the ``org:self#`` prefix."""
        return tuple(
            r.removeprefix(ORG_RELATION_PREFIX)
            for r in self.effective(permission).get(object_type, ())
            if r.startswith(ORG_RELATION_PREFIX)
        )

    def permissions(self) -> list[str]:
        return sorted(set(self._declared) | set(self._overrides))

    def is_overridden(self, permission: str) -> bool:
        return permission in self._overrides

    def with_overrides(self, overrides: Mapping[str, Mapping[str, str | Sequence[str]]]) -> Bindings:
        return Bindings(self._declared, {**self._overrides, **overrides})

    def validate(self, model: AuthorizationModel, permissions: Iterable[str] | None = None) -> None:
        """Raise :class:`AccessModelError` if a binding names an unknown type or relation."""
        problems: list[str] = []
        for perm in permissions if permissions is not None else self.permissions():
            for type_name, rels in self.effective(perm).items():
                if type_name not in model.types:
                    problems.append(f"{perm}: unknown object type {type_name!r}")
                    continue
                for rel in rels:
                    if rel.startswith(ORG_RELATION_PREFIX):
                        org_rel = rel.removeprefix(ORG_RELATION_PREFIX)
                        if type_name == "org":
                            problems.append(
                                f"{perm}: an org binding names org relations without {ORG_RELATION_PREFIX!r}"
                            )
                        elif org_rel not in model.types["org"].relations:
                            problems.append(f"{perm}: org has no relation {org_rel!r}")
                    elif rel not in model.types[type_name].relations or rel == PARENT:
                        problems.append(f"{perm}: {type_name} has no relation {rel!r}")
        if problems:
            raise AccessModelError("invalid permission bindings:\n- " + "\n- ".join(problems))
