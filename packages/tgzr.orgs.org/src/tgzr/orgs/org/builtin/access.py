"""Built-in ``access`` module: relation tuples and permission bindings (V3-D16, V3-D17).

- ``access.Tuple`` (stream id derived from ``object#relation@subject``): Written,
  Deleted. The access object of both events is the tuple's object, so only
  people who can see the object see who has access to it.
- ``access.Binding`` (stream id derived from the permission): Set, Reset. An org
  admin overrides which relations grant a permission, per object type.
- Queries: ``access.check`` ("may I?") and ``access.who`` (direct and inherited
  holders of an object).

The closure index (:mod:`tgzr.orgs.org.access`) is kept by the entities tree
follower, in the same transaction as the tree, so it is never behind the tree it
reads.
"""

from __future__ import annotations

from typing import Any

from tgzr.orgs.contract import NoParams
from tgzr.orgs.contract.builtins import access as contract
from tgzr.orgs.contract.builtins.access import (
    CheckParams,
    CheckResult,
    Grant,
    Holder,
    OrgRelationRow,
    PermissionGrant,
    PermissionRow,
    ResetBinding,
    Revoke,
    SetBinding,
    WhoParams,
    binding_stream_id,
    tuple_stream_id,
)
from tgzr.orgs.eventstore import AggregateNotFound
from tgzr.orgs.org.access import AccessModelError, make_tuple
from tgzr.orgs.org.auth import AUTHENTICATED
from tgzr.orgs.org.modules import CommandCtx, CommandRejected, Module, OrgAggregate, QueryCtx, event

NAMESPACE = "access"
PERM_ADMIN = "access:admin"
PERM_READ = "access:read"

module = Module(
    namespace=NAMESPACE,
    version="1.0.0",
    publisher="tgzr.orgs.org",
    description="Relation tuples and permission bindings (built in)",
    permissions={
        # Managers grant on their subtree; org admins everywhere (org:self#admin grants all).
        # Secret managers see and grant who reveals each secret. A module binds these on its
        # own object types (the storage module: storage managers on storages).
        PERM_ADMIN: {"entity": "manager", "org": "admin", "secret": "org:self#secrets:manager"},
        PERM_READ: {"entity": "viewer", "org": "member", "secret": "org:self#secrets:manager"},
    },
)


class Tuple(OrgAggregate):
    TOPIC = "access.Tuple"
    present: bool = False
    object: str = ""

    Written = contract.TupleWritten
    Deleted = contract.TupleDeleted

    def access_object(self) -> str:
        return self.object or "org:self"

    @event(Written)
    def _write(self, object: str, relation: str, subject: str) -> None:  # noqa: A002
        self.object = object
        self.present = True

    @event(Deleted)
    def _delete(self, object: str, relation: str, subject: str) -> None:  # noqa: A002
        self.object = object
        self.present = False


class Binding(OrgAggregate):
    TOPIC = "access.Binding"
    overridden: bool = False

    Set = contract.BindingSet
    Reset = contract.BindingReset

    @event(Set)
    def _set(self, permission: str, bindings: dict[str, list[str]]) -> None:
        self.overridden = True

    @event(Reset)
    def _reset(self, permission: str) -> None:
        self.overridden = False


module.aggregate(Tuple, read_permission=PERM_READ)
module.aggregate(Binding, read_permission=PERM_ADMIN)


def _load_or_blank(ctx: CommandCtx, cls: Any, stream_id: str) -> Any:
    try:
        return ctx.load(cls, stream_id)
    except AggregateNotFound:
        return cls.blank(stream_id)


def _tuple_object(ctx: Any, payload: Any, aggregate_id: str | None) -> str:
    return payload.object


def _validate(ctx: CommandCtx, obj: str, relation: str, subject: str) -> None:
    if subject.startswith("user:") and subject.endswith("|*"):
        # A user whose subject is "*" does not exist: every member is the userset org:self#member.
        raise CommandRejected(f"{subject!r} names no one: for every member, the subject is 'org:self#member'")
    org = ctx.module.org
    try:
        org.access_model.validate_tuple(make_tuple(obj, relation, subject))
    except (AccessModelError, ValueError) as e:
        raise CommandRejected(str(e)) from None


@module.command(contract.grant, aggregate=Tuple, permission=PERM_ADMIN, on=_tuple_object)
def grant(ctx: CommandCtx, payload: Grant) -> Tuple:
    """Write ``object#relation@subject`` (idempotent)."""
    _validate(ctx, payload.object, payload.relation, payload.subject)
    t = _load_or_blank(ctx, Tuple, tuple_stream_id(payload.object, payload.relation, payload.subject))
    if not t.present:
        t._write(object=payload.object, relation=payload.relation, subject=payload.subject)
    return t


@module.command(contract.revoke, aggregate=Tuple, permission=PERM_ADMIN, on=_tuple_object)
def revoke(ctx: CommandCtx, payload: Revoke) -> Tuple:
    """Delete ``object#relation@subject`` (idempotent)."""
    t = _load_or_blank(ctx, Tuple, tuple_stream_id(payload.object, payload.relation, payload.subject))
    if t.present:
        t._delete(object=payload.object, relation=payload.relation, subject=payload.subject)
    return t


@module.command(contract.set_binding, aggregate=Binding, permission=PERM_ADMIN)
def set_binding(ctx: CommandCtx, payload: SetBinding) -> Binding:
    """Override which relations grant a permission, per object type."""
    from tgzr.orgs.org.access import Bindings

    org = ctx.module.org
    try:  # the type's relations, or org relations as org:self#<relation> (not on org itself)
        Bindings({payload.permission: payload.bindings}).validate(org.access_model)
    except AccessModelError as e:
        raise CommandRejected(str(e).replace("invalid permission bindings:\n- ", "")) from None
    b = _load_or_blank(ctx, Binding, binding_stream_id(payload.permission))
    b._set(permission=payload.permission, bindings=payload.bindings)
    return b


@module.command(contract.reset_binding, aggregate=Binding, permission=PERM_ADMIN)
def reset_binding(ctx: CommandCtx, payload: ResetBinding) -> Binding:
    """Go back to the permission's declared bindings."""
    b = _load_or_blank(ctx, Binding, binding_stream_id(payload.permission))
    if b.overridden:
        b._reset(permission=payload.permission)
    return b


@module.query(contract.check, permission=AUTHENTICATED)
def check_query(ctx: QueryCtx, params: CheckParams) -> CheckResult:
    """May the caller use ``permission`` on ``object``? UIs ask rather than guess."""
    decision = ctx.module.org.decide(ctx.principal, params.permission, params.object)
    return CheckResult(allowed=decision.allowed, reason=decision.reason)


@module.query(contract.who, permission=PERM_READ, on=lambda ctx, params, _id: params.object)
def who_query(ctx: QueryCtx, params: WhoParams) -> list[Holder]:
    """Who holds which relation on the object, direct and inherited."""
    org = ctx.module.org
    return [Holder.model_validate(h) for h in org.access_index.who(ctx.conn, params.object)]


# -- review by admins (V3-D84): the Org relations and Permissions views ----------------------------

BUILTIN_ORG_RELATIONS = {
    "admin": ("Org admins", "Every permission on every object."),
    "member": ("Org members", "What the modules bind to members (every active member with the default seed)."),
    "reactor": ("Reactors", "Services that run reactors for the org."),
    "reactor_host": ("Reactor hosts", "May enroll machines that run reactors placed on the LAN."),
}


def _module_of(org: Any, permission: str) -> str:
    ns = permission.split(":", 1)[0]
    return ns if ns in org.registry.modules else "org"


@module.query(contract.org_relations, permission=PERM_READ)
def org_relations_query(ctx: QueryCtx, params: NoParams) -> list[OrgRelationRow]:
    """The relations on ``org:self``: built in, declared by modules (title, description), what
    each grants there (bindings, overrides marked) and who holds it. Tuples naming a relation no
    installed module declares are listed with ``installed`` False: they grant nothing."""
    from sqlalchemy import select
    from tgzr.orgs.org.access.closure import access_tuples as t

    org = ctx.module.org
    bindings = org.bindings(ctx.conn)
    rows: dict[str, OrgRelationRow] = {}
    for name, (title, description) in BUILTIN_ORG_RELATIONS.items():
        rows[name] = OrgRelationRow(relation=name, title=title, description=description, module="org")
    for ns, lm in org.registry.modules.items():
        for ref in lm.module.org_relations:
            rows[ref.relation] = OrgRelationRow(
                relation=ref.relation, title=ref.title, description=ref.description, module=ns
            )
    for perm in bindings.permissions():
        overridden = bindings.is_overridden(perm)
        for rel in bindings.relations_for(perm, "org"):
            if rel in rows:
                rows[rel].permissions.append(PermissionGrant(permission=perm, overridden=overridden))
        # Bindings naming an org relation for every object of a type (access:admin on storages).
        for object_type in bindings.effective(perm):
            for rel in bindings.org_relations_for(perm, object_type):
                if rel in rows:
                    grant = PermissionGrant(permission=f"{perm} on every {object_type}", overridden=overridden)
                    rows[rel].permissions.append(grant)
    held = ctx.conn.execute(
        select(t.c.relation, t.c.subject).where(t.c.object_type == "org", t.c.object_id == "self")
    ).all()
    for rel, subject in held:
        if rel not in rows:
            ns = rel.split(":", 1)[0] if ":" in rel else "org"
            rows[rel] = OrgRelationRow(relation=rel, title="relation not installed", module=ns, installed=False)
        rows[rel].holders.append(subject)
    for row in rows.values():
        row.holders.sort()
        row.permissions.sort(key=lambda g: g.permission)
    return sorted(rows.values(), key=lambda r: (r.module != "org", r.module, r.relation))


@module.query(contract.permissions, permission=PERM_READ)
def permissions_query(ctx: QueryCtx, params: NoParams) -> list[PermissionRow]:
    """For each permission the modules use or bind, the relations granting it on ``org`` and on
    ``entity`` (``org:self#admin`` grants every permission and is not listed)."""
    org = ctx.module.org
    bindings = org.bindings(ctx.conn)
    perms = set(bindings.permissions()) | org.registry.permissions()
    return [
        PermissionRow(
            permission=p,
            module=_module_of(org, p),
            org=list(bindings.relations_for(p, "org")),
            entity=list(bindings.relations_for(p, "entity")),
            overridden=bindings.is_overridden(p),
        )
        for p in sorted(perms)
    ]
