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

from tgzr.orgs.contract.builtins import access as contract
from tgzr.orgs.contract.builtins.access import (
    CheckParams,
    CheckResult,
    Grant,
    Holder,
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
        PERM_ADMIN: {"entity": "manager", "org": "admin"},
        PERM_READ: {"entity": "viewer", "org": "member"},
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
    org = ctx.module.org
    try:
        org.access_model.validate_tuple(make_tuple(obj, relation, subject))
    except (AccessModelError, ValueError) as e:
        raise CommandRejected(str(e)) from None


@module.command(contract.grant, aggregate=Tuple, permission=PERM_ADMIN, on=_tuple_object)
def grant(ctx: CommandCtx, payload: Grant) -> Tuple:
    """Write ``object#relation@subject`` (idempotent)."""
    _validate(ctx, payload.object, payload.relation, payload.subject)
    if payload.subject.startswith("user:") and payload.subject.endswith("|*"):
        # A user whose subject is "*" does not exist: every member is the userset
        # org:self#member. Refused here only: a stored tuple of this form must still replay
        # (and be revoked).
        raise CommandRejected(f"{payload.subject!r} names no one: for every member, the subject is 'org:self#member'")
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
    org = ctx.module.org
    for type_name, relations in payload.bindings.items():
        for rel in relations:
            if rel not in org.access_model.relations_of(type_name):
                raise CommandRejected(f"{type_name} has no relation {rel!r}")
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
