"""Built-in ``org`` module: module installs, upgrades and uninstalls (D47).

Each requested change is an ``org.ModuleChange`` aggregate, so the log says
who asked for what, and what came of it:

* ``request`` (``org:modules:admin``) validates the change and records
  ``Requested``. Nothing else happens in the command itself.
* The ``apply_change`` reaction then writes ``.tgzr/module-op.json`` and
  signals the supervisor (:mod:`tgzr.orgs.org.supervisor`), which stops the
  org, runs the installer and starts the org again. Writing the request is
  idempotent (keyed by the aggregate id), so a reaction replayed after the
  restart never applies a change twice.
* At the next start, :func:`record_results` records ``Completed`` (ok or
  error) for each result the supervisor wrote, acting as
  ``org|supervisor``. ``complete`` refuses any other caller.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from tgzr.orgs.contract.builtins import org as contract
from tgzr.orgs.contract.builtins.org import CompleteModuleChange, RequestModuleChange
from tgzr.orgs.org.auth import system_principal
from tgzr.orgs.org.builtin.org_module import module
from tgzr.orgs.org.module_ops import ModuleOp, ModuleOps, notify_supervisor, split_requirements, supervisor_pid
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    EventFilter,
    OrgAggregate,
    ReactionCtx,
    StoredEvent,
    event,
)

if TYPE_CHECKING:
    from tgzr.orgs.org.org import Org

log = logging.getLogger(__name__)

PERM_MODULES_ADMIN = "org:modules:admin"
SUPERVISOR = "supervisor"


class ModuleChange(OrgAggregate):
    TOPIC = "org.ModuleChange"

    class Requested(OrgAggregate.Created):
        TOPIC = "org.ModuleChange.Requested"
        op: str
        requirement: str | None
        namespace: str | None
        distribution: str | None
        index: str | None

    class Completed(OrgAggregate.Event):
        TOPIC = "org.ModuleChange.Completed"
        ok: bool
        error: str | None
        backup: str | None

    @event(Requested)
    def __init__(
        self,
        op: str,
        requirement: str | None,
        namespace: str | None,
        distribution: str | None,
        index: str | None,
    ) -> None:
        self.op = op
        self.requirement = requirement
        self.namespace = namespace
        self.distribution = distribution
        self.index = index
        self.status = "requested"

    @event(Completed)
    def _complete(self, ok: bool, error: str | None, backup: str | None) -> None:
        self.status = "done" if ok else "failed"


module.aggregate(ModuleChange, read_permission=PERM_MODULES_ADMIN)


# -- request ----------------------------------------------------------------------


def _norm(url: str) -> str:
    return url.rstrip("/")


def open_requests(ctx: CommandCtx | ReactionCtx) -> list[str]:
    """Ids of the changes requested but not completed, read from the log."""
    flt = EventFilter(event_types=frozenset({ModuleChange.Requested.TOPIC, ModuleChange.Completed.TOPIC}))
    open_: dict[str, None] = {}
    after = 0
    while batch := ctx.module.read_events(after=after, limit=500, filter=flt):
        for ev in batch:
            if ev.event_type == ModuleChange.Requested.TOPIC:
                open_[ev.stream_id] = None
            else:
                open_.pop(ev.stream_id, None)
        after = batch[-1].position
    return list(open_)


def _installed_distribution(org: Org, requirement: str) -> str | None:
    try:
        name = canonicalize_name(Requirement(requirement).name)
    except InvalidRequirement:
        return None
    for ns, lm in org.registry.modules.items():
        if lm.distribution and canonicalize_name(lm.distribution) == name:
            return ns
    return None


def _install(org: Org, p: RequestModuleChange) -> ModuleChange:
    from tgzr.orgs.org.installer import is_local

    s = org.settings
    reqs = split_requirements(p.requirement or "")
    if not reqs:
        raise CommandRejected("install needs a requirement")
    for req in reqs:
        if Path(req).expanduser().exists() or "://" in req or req.startswith((".", "/", "~")):
            if not s.allow_local_modules:
                raise CommandRejected("paths and URLs are only allowed with allow_local_modules (development)")
            continue
        try:
            Requirement(req)
        except InvalidRequirement as e:
            raise CommandRejected(f"invalid requirement: {e}") from None
        if ns := _installed_distribution(org, req):
            raise CommandRejected(f"{req} is already installed as module {ns!r}: upgrade it instead")
    if len({is_local(r) for r in reqs}) > 1:
        raise CommandRejected("install local folders and packages from an index separately")
    index = (p.index or "").strip() or None
    if index and _norm(index) not in {_norm(u) for u in s.trusted_indexes()}:
        raise CommandRejected("the index must be one of the trusted publishers' indexes (trusted_publishers)")
    return ModuleChange(op="install", requirement="\n".join(reqs), namespace=None, distribution=None, index=index)


def _installed(org: Org, namespace: str | None):
    lm = org.registry.modules.get(namespace or "")
    if lm is None:
        raise CommandRejected(f"module {namespace!r} is not installed")
    if lm.source in ("core", "builtin") or lm.distribution is None:
        raise CommandRejected(f"module {namespace!r} is built in")
    return lm


def _upgrade(org: Org, p: RequestModuleChange) -> ModuleChange:
    lm = _installed(org, p.namespace)
    if not lm.source.startswith("registry:"):
        raise CommandRejected(
            f"module {p.namespace!r} is installed from a local path (editable): its code is already live, "
            "restart the org to load changes"
        )
    version = (p.version or "").strip()
    req = f"{lm.distribution}=={version}" if version else lm.distribution
    try:
        Requirement(req)
    except InvalidRequirement as e:
        raise CommandRejected(f"invalid version: {e}") from None
    return ModuleChange(
        op="upgrade",
        requirement=req,
        namespace=p.namespace,
        distribution=lm.distribution,
        index=lm.source.removeprefix("registry:"),
    )


def _uninstall(org: Org, p: RequestModuleChange) -> ModuleChange:
    lm = _installed(org, p.namespace)
    dependents = sorted(ns for ns, other in org.registry.modules.items() if p.namespace in other.module.requires)
    if dependents:
        raise CommandRejected(f"module {p.namespace!r} is required by {', '.join(dependents)}: uninstall them first")
    return ModuleChange(
        op="uninstall", requirement=None, namespace=p.namespace, distribution=lm.distribution, index=None
    )


def _pin(org: Org) -> ModuleChange:
    from tgzr.orgs.org.installer import needs_pin

    s = org.settings
    if not any(
        needs_pin(lm.source.removeprefix("registry:"), s.publisher_indexes(lm.module.publisher))
        for lm in org.registry.modules.values()
        if lm.source.startswith("registry:")
    ):
        raise CommandRejected("every module comes from its publisher's main index: nothing to pin")
    return ModuleChange(op="pin", requirement=None, namespace=None, distribution=None, index=None)


@module.command(contract.request_module_change, aggregate=ModuleChange, permission=PERM_MODULES_ADMIN)
def request(ctx: CommandCtx, payload: RequestModuleChange) -> ModuleChange:
    """Install, upgrade or uninstall a module, or pin the modules to their publishers' main
    indexes. The org restarts to apply it
    (it must run under the supervisor, 'tgzr.orgs.org run'); the outcome is
    recorded as ``org.ModuleChange.Completed``."""
    org: Org = ctx.module.org
    if supervisor_pid() is None:
        raise CommandRejected(
            "module changes need the org to run under its supervisor ('tgzr.orgs.org run' without "
            "--no-supervisor); use 'tgzr.orgs.org modules install/uninstall' otherwise"
        )
    ops = ModuleOps(org.settings.project_dir)
    if ops.pending() is not None or open_requests(ctx):
        raise CommandRejected("another module change is in progress")
    match payload.op:
        case "install":
            return _install(org, payload)
        case "upgrade":
            return _upgrade(org, payload)
        case "pin":
            return _pin(org)
        case _:
            return _uninstall(org, payload)


@module.command(contract.complete_module_change, aggregate=ModuleChange, permission=PERM_MODULES_ADMIN)
def complete(ctx: CommandCtx, change: ModuleChange, payload: CompleteModuleChange) -> None:
    """Recorded by the org itself after a restart; refused for any other caller."""
    p = ctx.principal
    if not (p.issuer == "org" and p.subject == SUPERVISOR and p.kind == "system"):
        raise CommandRejected("only the org records the outcome of a module change")
    if change.status == "requested":
        change._complete(payload.ok, payload.error, payload.backup)


# -- hand-over to the supervisor ------------------------------------------------------


@module.reaction(ModuleChange.Requested.TOPIC, name="apply_change")
def apply_change(ctx: ReactionCtx, ev: StoredEvent) -> None:
    org: Org = ctx.module.org
    ops = ModuleOps(org.settings.project_dir)
    if ev.stream_id in ops.done_ids():
        return  # applied already: this is a replay after the restart
    if supervisor_pid() is None:
        log.warning("module change %s requested, but this org has no supervisor: not applied", ev.stream_id)
        return
    op = ModuleOp(
        id=ev.stream_id,
        op=ev.data["op"],
        requirement=ev.data.get("requirement"),
        namespace=ev.data.get("namespace"),
        distribution=ev.data.get("distribution"),
        index=ev.data.get("index"),
        actor=ev.actor,
        requested_at=ev.occurred_at.isoformat(timespec="seconds"),
    )
    if ops.submit(op):
        notify_supervisor()


def record_results(org: Org) -> int:
    """Record ``Completed`` for every result the supervisor wrote that the
    log does not have yet. Called by :meth:`Org.start`."""
    results = ModuleOps(org.settings.project_dir).history()
    if not results:
        return 0
    flt = EventFilter(event_types=frozenset({ModuleChange.Completed.TOPIC}))
    completed: set[str] = set()
    after = 0
    while batch := org.store.read(after=after, limit=500, filter=flt):
        completed |= {ev.stream_id for ev in batch}
        after = batch[-1].position
    who = system_principal(SUPERVISOR, (PERM_MODULES_ADMIN,))
    n = 0
    for r in results:
        if r.id in completed:
            continue
        try:
            org.commands.execute(
                who,
                ModuleChange.TOPIC,
                "complete",
                CompleteModuleChange(ok=r.ok, error=r.error, backup=r.backup),
                r.id,
            )
            n += 1
        except Exception as e:  # e.g. a result from another org's log
            log.warning("cannot record the outcome of module change %s: %s", r.id, e)
    return n
