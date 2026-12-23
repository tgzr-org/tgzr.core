"""Built-in ``org`` module: reactor hosts enrolled by a human login (V3-D55).

* A person with ``org:self#reactor_host`` (or an org admin) signs in on a
  machine and enrolls it (``POST /hosts/enroll``, ``tgzr reactors host
  enroll``): ``org.Host.Enrolled {name, enrolled_by, secret_hash}``. The host
  gets its own credential (an id and a secret shown once, kept in its OS
  keyring); the org keeps the secret's SHA-256.
* With it, the host asks ``POST /reactors/{name}/token`` for short service
  tokens of the reactors declared ``placement: lan`` and lists them with
  ``GET /hosts/me/reactors``. An admin removes a host to cut it off; removing
  the person who enrolled it does not.
* Hosts report their DCC installs (V3-D57, ``POST /hosts/me/dccs``):
  ``org.Host.DccsReported {dccs}`` when the set changed. The ``org.host_dccs``
  catalog lets the org resolve ``dcc:*`` environments for the farm (no DCC on
  the submitting side).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import JSON, Column, DateTime, Integer, MetaData, String, Table, delete, insert, select, update
from tgzr.orgs.contract import NoParams
from tgzr.orgs.contract.builtins import hosts as contract
from tgzr.orgs.contract.builtins.hosts import EnrollHost, HostDccRow, HostDccsParams, HostRow, ReportDccs
from tgzr.orgs.org.auth import PERM_SERVICES_ADMIN, PERM_SERVICES_READ
from tgzr.orgs.org.builtin.org_module import module
from tgzr.orgs.org.modules import CommandCtx, CommandRejected, NoPayload, OrgAggregate, Projection, QueryCtx, event

PERM_HOSTS_ENROLL = "org:hosts:enroll"
PERM_HOSTS_REPORT = "org:hosts:report"  # the host itself (its credential, POST /hosts/me/dccs)
HOSTS_PROJECTION = "org.hosts"
HOST_DCCS_PROJECTION = "org.host_dccs"

hosts_md = MetaData()
org_hosts = Table(
    "org_hosts",
    hosts_md,
    Column("id", String(64), primary_key=True),
    Column("name", String(64), nullable=False),
    Column("enrolled_by", String, nullable=False),
    Column("enrolled_at", DateTime(timezone=True), nullable=True),
    Column("secret_hash", String(64), nullable=False),
    Column("state", String(16), nullable=False),
    Column("version", Integer, nullable=False),
)


class Host(OrgAggregate):
    TOPIC = "org.Host"

    class Enrolled(OrgAggregate.Created):
        TOPIC = "org.Host.Enrolled"
        name: str
        enrolled_by: str
        secret_hash: str

    class Removed(OrgAggregate.Event):
        TOPIC = "org.Host.Removed"

    class DccsReported(OrgAggregate.Event):
        """The host's DCC installs (the whole set, V3-D57)."""

        TOPIC = "org.Host.DccsReported"
        host: str  # its name, for the catalog
        dccs: list[dict[str, Any]]

    @event(Enrolled)
    def __init__(self, name: str, enrolled_by: str, secret_hash: str) -> None:
        self.name = name
        self.removed = False
        self.dccs: list[dict[str, Any]] = []

    @event(DccsReported)
    def _dccs(self, host: str, dccs: list[dict[str, Any]]) -> None:
        self.dccs = dccs

    @event(Removed)
    def _remove(self) -> None:
        self.removed = True


module.aggregate(Host, read_permission=PERM_SERVICES_READ)


@module.command(contract.enroll_host, aggregate=Host, permission=PERM_HOSTS_ENROLL)
def enroll(ctx: CommandCtx, payload: EnrollHost) -> Host:
    with ctx.module.read_connection() as conn:
        taken = conn.execute(
            select(org_hosts.c.id).where(org_hosts.c.name == payload.name, org_hosts.c.state == "enrolled")
        ).first()
    if taken is not None:
        raise CommandRejected(f"a host named {payload.name!r} is already enrolled: remove it first")
    return Host(name=payload.name, enrolled_by=ctx.actor, secret_hash=payload.secret_hash)


@module.command(contract.remove_host, aggregate=Host, permission=PERM_SERVICES_ADMIN)
def remove(ctx: CommandCtx, host: Host, payload: NoPayload) -> None:
    if not host.removed:
        host._remove()


@module.command(contract.report_host_dccs, aggregate=Host, permission=PERM_HOSTS_REPORT)
def report_dccs(ctx: CommandCtx, host: Host, payload: ReportDccs) -> None:
    """The host's DCC installs replace the last report; nothing is recorded when unchanged."""
    if host.removed:
        raise CommandRejected(f"host {host.name!r} is removed")
    dccs = [d.model_dump() for d in sorted(payload.dccs, key=lambda d: (d.name, d.version, d.python_platform))]
    if dccs != host.dccs:
        host._dccs(host=host.name, dccs=dccs)


class HostsProjection(Projection):
    name = HOSTS_PROJECTION
    metadata = hosts_md
    event_types = frozenset({Host.Enrolled.TOPIC, Host.Removed.TOPIC})

    def handle(self, conn: Any, ev: Any) -> None:
        t = org_hosts
        if ev.event_type == Host.Enrolled.TOPIC:
            d = ev.data
            conn.execute(
                insert(t).values(
                    id=ev.aggregate_id,
                    name=d["name"],
                    enrolled_by=d["enrolled_by"],
                    enrolled_at=ev.occurred_at,
                    secret_hash=d["secret_hash"],
                    state="enrolled",
                    version=ev.aggregate_version,
                )
            )
        else:
            conn.execute(
                update(t).where(t.c.id == ev.aggregate_id).values(state="removed", version=ev.aggregate_version)
            )


module.projection(HostsProjection())

host_dccs_md = MetaData()
org_host_dccs = Table(
    "org_host_dccs",
    host_dccs_md,
    Column("host_id", String(64), primary_key=True),
    Column("name", String(32), primary_key=True),
    Column("version", String(64), primary_key=True),
    Column("python_platform", String(64), primary_key=True),
    Column("host", String(64), nullable=False),
    Column("python_version", String(8), nullable=False),
    Column("provided", JSON, nullable=False),
    Column("reported_at", DateTime(timezone=True), nullable=True),
)


class HostDccsProjection(Projection):
    """The catalog of the enrolled hosts' DCC installs (V3-D57)."""

    name = HOST_DCCS_PROJECTION
    metadata = host_dccs_md
    event_types = frozenset({Host.Enrolled.TOPIC, Host.DccsReported.TOPIC, Host.Removed.TOPIC})

    def handle(self, conn: Any, ev: Any) -> None:
        t = org_host_dccs
        if ev.event_type == Host.Enrolled.TOPIC:
            return  # no DCC yet; the name comes with each report
        conn.execute(delete(t).where(t.c.host_id == ev.aggregate_id))
        if ev.event_type != Host.DccsReported.TOPIC:
            return
        host = ev.data.get("host") or ev.aggregate_id
        for d in ev.data.get("dccs") or ():
            conn.execute(
                insert(t).values(
                    host_id=ev.aggregate_id,
                    host=host,
                    name=d["name"],
                    version=d["version"],
                    python_version=d["python_version"],
                    python_platform=d["python_platform"],
                    provided=d.get("provided") or {},
                    reported_at=ev.occurred_at,
                )
            )


module.projection(HostDccsProjection())


@module.query(contract.host_dccs, permission=PERM_SERVICES_READ, projections=(HOST_DCCS_PROJECTION, HOSTS_PROJECTION))
def host_dccs_query(ctx: QueryCtx, params: HostDccsParams) -> list[HostDccRow]:
    """The DCC installs the enrolled hosts reported (``dcc``: one DCC)."""
    t = org_host_dccs
    q = select(t).order_by(t.c.name, t.c.version, t.c.host)
    if params.dcc:
        q = q.where(t.c.name == params.dcc)
    return [HostDccRow.model_validate({k: r._mapping[k] for k in HostDccRow.model_fields}) for r in ctx.conn.execute(q)]


def farm_dcc(conn: Any, name: str, version: str, python_platform: str | None = None) -> HostDccRow | None:
    """The newest report of DCC ``name`` at ``version`` (and platform) among the enrolled hosts:
    the target and bundled packages the org resolves a farm ``dcc:*`` environment with."""
    t = org_host_dccs
    q = select(t).where(t.c.name == name, t.c.version == version).order_by(t.c.reported_at.desc())
    if python_platform:
        q = q.where(t.c.python_platform == python_platform)
    r = conn.execute(q).first()
    return None if r is None else HostDccRow.model_validate({k: r._mapping[k] for k in HostDccRow.model_fields})


@module.query(contract.list_hosts, permission=PERM_SERVICES_READ, projections=(HOSTS_PROJECTION,))
def hosts_query(ctx: QueryCtx, params: NoParams) -> list[HostRow]:
    rows = ctx.conn.execute(select(org_hosts).where(org_hosts.c.state == "enrolled").order_by(org_hosts.c.name))
    return [HostRow.model_validate({k: r._mapping[k] for k in HostRow.model_fields}) for r in rows]


def fresh(org: Any, projection: str) -> None:
    """Let ``projection`` reach the log's head before reading it (read your writes)."""
    runner = org.projections.get(projection)
    if org.followers.running:
        runner.wait_for(org.store.max_position(), 2.0)
    else:
        runner.catch_up()


def enrolled_host(org: Any, host_id: str, secret: str) -> Any:
    """The enrolled host whose credential this is, or None (fresh from the database)."""
    from tgzr.orgs.org.service_tokens import secret_matches

    fresh(org, HOSTS_PROJECTION)
    with org.read_engine.connect() as conn:
        row = conn.execute(select(org_hosts).where(org_hosts.c.id == host_id, org_hosts.c.state == "enrolled")).first()
    if row is None or not secret_matches(secret, row.secret_hash):
        return None
    return row


def host_is_enrolled(org: Any, name: str) -> bool:
    with org.read_engine.connect() as conn:
        row = conn.execute(
            select(org_hosts.c.id).where(org_hosts.c.name == name, org_hosts.c.state == "enrolled")
        ).first()
    return row is not None
