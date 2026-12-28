"""Built-in ``org`` module (D46): members, services, the join policy, module changes, hosts,
reactors, publisher policy and blobs register their commands and queries on it.

Org roles are gone (V3-D84, v0.400): org-level permissions come through relations on
``org:self`` (built-in ``admin``, ``member``, ``reactor``, ``reactor_host``, and the
relations modules declare). The ``org`` module declares two of its own,
``org:members_manager`` and ``org:services_manager``.
"""

from __future__ import annotations

import logging

from tgzr.orgs.contract import NoParams, OrgRelationRef
from tgzr.orgs.contract.builtins import org as contract
from tgzr.orgs.org.auth import AUTHENTICATED, PERM_SERVICES_ADMIN, PERM_SERVICES_READ
from tgzr.orgs.org.members import PERM_MEMBERS_ADMIN, PERM_MEMBERS_READ
from tgzr.orgs.org.modules import CommandCtx, CommandRejected, Module, OrgAggregate, QueryCtx, event

# V3-D84: who manages members, and services, without being an admin.
MEMBERS_MANAGER = OrgRelationRef(
    "org",
    "members_manager",
    title="Member managers",
    description="Invite, suspend and remove members, and set the join policy.",
)
SERVICES_MANAGER = OrgRelationRef(
    "org",
    "services_manager",
    title="Service managers",
    description="Register, rotate and remove services, reactor hosts and reactors.",
)

# The schema version of this module's projection, not the package version.
module = Module(
    namespace="org",
    version="1.2.0",
    publisher="tgzr.orgs.org",
    description="Org members, services, join policy and module changes (built in)",
    org_relations=[MEMBERS_MANAGER, SERVICES_MANAGER],
    permissions={
        # V3-D55: enrolling a reactor host is for org admins and people given org:self#reactor_host.
        "org:hosts:enroll": {"org": ["admin", "reactor_host"]},
        PERM_MEMBERS_READ: {"org": ["admin", MEMBERS_MANAGER.relation]},
        PERM_MEMBERS_ADMIN: {"org": ["admin", MEMBERS_MANAGER.relation]},
        PERM_SERVICES_READ: {"org": ["admin", SERVICES_MANAGER.relation]},
        PERM_SERVICES_ADMIN: {"org": ["admin", SERVICES_MANAGER.relation]},
    },
)


@module.query(contract.attention, permission=AUTHENTICATED)
def attention(ctx: QueryCtx, params: NoParams) -> contract.AttentionResult:
    """The sum of every module's ``Module(attention=fn)`` for the caller (desktop badges).
    A failing module counts 0 (logged): a badge never breaks the client."""
    by_module: dict[str, int] = {}
    details: dict[str, contract.Attention] = {}
    for ns, lm in ctx.module.org.registry.modules.items():
        fn = lm.module.attention
        if fn is None:
            continue
        mctx = QueryCtx(ctx.module.org.commands.module_context(ns), ctx.principal, ctx.conn)
        try:
            found = fn(mctx)
            if isinstance(found, contract.Attention):
                details[ns] = found
                found = found.count
            by_module[ns] = max(0, int(found))
        except Exception:  # noqa: BLE001 - one module must not break the badge
            logging.getLogger(__name__).exception("attention of module %s failed", ns)
            by_module[ns] = 0
    return contract.AttentionResult(count=sum(by_module.values()), by_module=by_module, details=details)


# -- the log's first event (V3-D85) --------------------------------------------------------------


class OrgLog(OrgAggregate):
    """One stream (``LOG_STREAM_ID``): ``org.Log.Started`` opens every log since 0.400."""

    TOPIC = "org.Log"

    class Started(OrgAggregate.Event):
        TOPIC = contract.LOG_STARTED
        format: int
        version: str

    @event(Started)
    def _open(self, format: int, version: str) -> None:  # noqa: A002 - the event's field
        self.format = format


module.aggregate(OrgLog, read_permission="org:log:read")


@module.command(contract.start_log, aggregate=OrgLog, permission="org:log:start")
def start_log(ctx: CommandCtx, payload: contract.StartLog) -> OrgLog:
    """Written by ``migrate`` on an empty log; refused to anyone but the org."""
    if ctx.principal.kind != "system":
        raise CommandRejected("only the org starts its log")
    log_ = OrgLog.blank(contract.LOG_STREAM_ID)
    log_._open(format=payload.format, version=payload.version)
    return log_
