"""Built-in ``org`` module: reactor declarations and health (headless.md
"Running reactors").

* ``org.Reactor``: ``Declared {name, package, version, publisher, placement,
  service_id, script}``, ``Updated``, ``Removed``. Only packages of the org's
  accepted publishers (V3-D26) may be declared, acting as a registered service.
* **Heartbeats** are not events (they would flood the log): the reactor's
  service posts ``/admin/reactors/{name}/heartbeat`` every 30 s and the org
  keeps the last one per reactor in a plain table.
* ``org.reactors`` lists them with their health: the version running, how many
  events behind, last seen, online (a heartbeat in the last 90 s).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Column, DateTime, Integer, MetaData, String, Table, delete, insert, select, update
from tgzr.orgs.contract import NoParams
from tgzr.orgs.contract.builtins import reactors as contract
from tgzr.orgs.contract.builtins.reactors import DeclareReactor, ReactorHeartbeat, ReactorRow, UpdateReactor
from tgzr.orgs.org.auth import PERM_SERVICES_ADMIN, PERM_SERVICES_READ, Forbidden, Principal
from tgzr.orgs.org.builtin.org_module import module
from tgzr.orgs.org.builtin.services import org_services
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    NoPayload,
    OrgAggregate,
    Projection,
    QueryCtx,
    UniqueValue,
    event,
)

log = logging.getLogger(__name__)

REACTORS_PROJECTION = "org.reactors"
ONLINE_WITHIN = timedelta(seconds=90)

reactors_md = MetaData()
org_reactors = Table(
    "org_reactors",
    reactors_md,
    Column("id", String(64), primary_key=True),
    Column("name", String(64), nullable=False, unique=True),
    Column("package", String(200), nullable=False),
    Column("version", String(64), nullable=False),
    Column("publisher", String(200), nullable=False),
    Column("placement", String(16), nullable=False),
    Column("service_id", String(64), nullable=False),
    Column("script", String(200), nullable=False),
    Column("state", String(16), nullable=False),
    Column("version_no", Integer, nullable=False),
)
# Not a projection of events: the last heartbeat of each reactor (rebuilt projections lose it, harmlessly).
org_reactor_heartbeats = Table(
    "org_reactor_heartbeats",
    reactors_md,
    Column("name", String(64), primary_key=True),
    Column("position", Integer, nullable=False),
    Column("version", String(64), nullable=False),
    Column("seen_at", DateTime(timezone=True), nullable=False),
)


class Reactor(OrgAggregate):
    TOPIC = "org.Reactor"

    class Declared(OrgAggregate.Created):
        TOPIC = "org.Reactor.Declared"
        name: str
        package: str
        version: str
        publisher: str
        placement: str
        service_id: str
        script: str

    class Updated(OrgAggregate.Event):
        TOPIC = "org.Reactor.Updated"
        version: str
        placement: str

    class Removed(OrgAggregate.Event):
        TOPIC = "org.Reactor.Removed"

    @event(Declared)
    def __init__(
        self, name: str, package: str, version: str, publisher: str, placement: str, service_id: str, script: str
    ) -> None:
        self.name = name
        self.package_version = version  # OrgAggregate.version is the stream's version
        self.placement = placement
        self.removed = False

    @event(Updated)
    def _update(self, version: str, placement: str) -> None:
        self.package_version = version
        self.placement = placement

    @event(Removed)
    def _remove(self) -> None:
        self.removed = True


module.aggregate(Reactor, read_permission=PERM_SERVICES_READ)

# A log written up to 0.401.3 may give one name to two reactors: the first keeps it.
NAMES = UniqueValue(
    org_reactors.c.name,
    projection=REACTORS_PROJECTION,
    taken_by=[Reactor.Declared],
    freed_by=[Reactor.Removed],
    live=org_reactors.c.state == "declared",
)


def _accepted_publishers(ctx: CommandCtx) -> set[str]:
    from tgzr.orgs.org.builtin.publisher_policy import org_publisher_policy

    with ctx.module.read_connection() as conn:
        row = conn.execute(select(org_publisher_policy.c.accepted)).first()
    if row is not None:
        return set(dict(row[0]))
    return set(dict(ctx.module.org.settings.trusted_publishers))


@module.command(contract.declare_reactor, aggregate=Reactor, permission=PERM_SERVICES_ADMIN)
def declare(ctx: CommandCtx, payload: DeclareReactor) -> Reactor:
    """A reactor that runs for this org, from an accepted publisher, acting as a registered service."""
    if payload.publisher not in _accepted_publishers(ctx):
        raise CommandRejected(
            f"publisher {payload.publisher!r} is not accepted by this org: add it to the publisher policy first"
        )
    with ctx.module.read_connection() as conn:
        svc = conn.execute(select(org_services.c.state).where(org_services.c.id == payload.service_id)).first()
    if svc is None or svc.state != "active":
        raise CommandRejected(f"no active service {payload.service_id}: register it first ('services create')")
    if ctx.holder_of(NAMES, payload.name) is not None:
        raise CommandRejected(f"a reactor named {payload.name!r} is already declared")
    return Reactor(**payload.model_dump())


@module.command(contract.update_reactor, aggregate=Reactor, permission=PERM_SERVICES_ADMIN)
def update_reactor(ctx: CommandCtx, reactor: Reactor, payload: UpdateReactor) -> None:
    if reactor.removed:
        raise CommandRejected(f"reactor {reactor.name} was removed")
    placement = payload.placement or reactor.placement
    if (payload.version, placement) != (reactor.package_version, reactor.placement):
        reactor._update(version=payload.version, placement=placement)


@module.command(contract.remove_reactor, aggregate=Reactor, permission=PERM_SERVICES_ADMIN)
def remove_reactor(ctx: CommandCtx, reactor: Reactor, payload: NoPayload) -> None:
    if not reactor.removed:
        reactor._remove()


class ReactorsProjection(Projection):
    name = REACTORS_PROJECTION
    metadata = reactors_md
    event_types = frozenset({Reactor.Declared.TOPIC, Reactor.Updated.TOPIC, Reactor.Removed.TOPIC})

    def handle(self, conn: Any, ev: Any) -> None:
        t = org_reactors
        row = t.c.id == ev.stream_id
        v = ev.stream_version
        d = ev.data
        match ev.event_type:
            case "org.Reactor.Declared":
                conn.execute(delete(t).where(t.c.name == d["name"], t.c.state == "removed"))
                if (other := NAMES.other(conn, d["name"], ev.stream_id)) is not None:
                    log.warning("reactor %s left out: reactor %s has the same name", ev.stream_id, other)
                    return  # its later events find no row
                conn.execute(
                    insert(t).values(
                        id=ev.stream_id,
                        name=d["name"],
                        package=d["package"],
                        version=d.get("version") or "",
                        publisher=d["publisher"],
                        placement=d["placement"],
                        service_id=d["service_id"],
                        script=d.get("script") or "",
                        state="declared",
                        version_no=v,
                    )
                )
            case "org.Reactor.Updated":
                conn.execute(update(t).where(row).values(version=d["version"], placement=d["placement"], version_no=v))
            case "org.Reactor.Removed":
                conn.execute(update(t).where(row).values(state="removed", version_no=v))


module.projection(ReactorsProjection())


@module.query(contract.list_reactors, permission=PERM_SERVICES_READ, projections=(REACTORS_PROJECTION,))
def reactors_query(ctx: QueryCtx, params: NoParams) -> list[ReactorRow]:
    """The declared reactors with their health."""
    r, h = org_reactors, org_reactor_heartbeats
    head = ctx.module.org.store.max_position()
    now = datetime.now(UTC)
    rows = ctx.conn.execute(
        select(r, h.c.position, h.c.version.label("running_version"), h.c.seen_at)
        .select_from(r.outerjoin(h, h.c.name == r.c.name))
        .where(r.c.state == "declared")
        .order_by(r.c.name)
    ).mappings()
    out: list[ReactorRow] = []
    for m in rows:
        seen = m["seen_at"]
        if seen is not None and seen.tzinfo is None:
            seen = seen.replace(tzinfo=UTC)
        out.append(
            ReactorRow(
                **{
                    k: m[k]
                    for k in (
                        "id",
                        "name",
                        "package",
                        "version",
                        "publisher",
                        "placement",
                        "service_id",
                        "script",
                        "state",
                    )
                },
                running_version=m["running_version"],
                position=m["position"],
                behind=max(0, head - m["position"]) if m["position"] is not None else None,
                seen_at=seen,
                online=seen is not None and now - seen < ONLINE_WITHIN,
            )
        )
    return out


def record_heartbeat(org: Any, principal: Principal, name: str, beat: ReactorHeartbeat) -> None:
    """``POST /admin/reactors/{name}/heartbeat``: only the reactor's own service may beat for it."""
    with org.read_engine.connect() as conn:
        row = conn.execute(
            select(org_reactors.c.service_id).where(org_reactors.c.name == name, org_reactors.c.state == "declared")
        ).first()
    if row is None:
        raise Forbidden(f"heartbeat of an undeclared reactor {name!r}", "org:self")
    service = org.service_book.by_identity(principal.issuer, principal.subject) if principal.kind == "service" else None
    if service is None or service.id != row.service_id:
        raise Forbidden(f"heartbeat of reactor {name!r} (only its own service)", "org:self")
    h = org_reactor_heartbeats
    values = {"position": beat.position, "version": beat.version, "seen_at": datetime.now(UTC)}
    with org.engine.begin() as conn:
        done = conn.execute(update(h).where(h.c.name == name).values(**values)).rowcount
        if not done:
            conn.execute(insert(h).values(name=name, **values))
