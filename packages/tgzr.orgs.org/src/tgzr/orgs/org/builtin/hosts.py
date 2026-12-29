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
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Column, DateTime, Integer, MetaData, String, Table, insert, select, update
from tgzr.orgs.contract import NoParams
from tgzr.orgs.contract.builtins import hosts as contract
from tgzr.orgs.contract.builtins.hosts import EnrollHost, HostRow
from tgzr.orgs.org.auth import PERM_SERVICES_ADMIN, PERM_SERVICES_READ
from tgzr.orgs.org.builtin.org_module import module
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

PERM_HOSTS_ENROLL = "org:hosts:enroll"
HOSTS_PROJECTION = "org.hosts"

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

    @event(Enrolled)
    def __init__(self, name: str, enrolled_by: str, secret_hash: str) -> None:
        self.name = name
        self.removed = False

    @event(Removed)
    def _remove(self) -> None:
        self.removed = True


module.aggregate(Host, read_permission=PERM_SERVICES_READ)

# A log written up to 0.401.3 may give one name to two hosts: both stay listed, each with its own
# credential, until an admin removes one.
NAMES = UniqueValue(
    org_hosts.c.name,
    projection=HOSTS_PROJECTION,
    taken_by=[Host.Enrolled],
    freed_by=[Host.Removed],
    live=org_hosts.c.state == "enrolled",
)


@module.command(contract.enroll_host, aggregate=Host, permission=PERM_HOSTS_ENROLL)
def enroll(ctx: CommandCtx, payload: EnrollHost) -> Host:
    if ctx.holder_of(NAMES, payload.name) is not None:
        raise CommandRejected(f"a host named {payload.name!r} is already enrolled: remove it first")
    return Host(name=payload.name, enrolled_by=ctx.actor, secret_hash=payload.secret_hash)


@module.command(contract.remove_host, aggregate=Host, permission=PERM_SERVICES_ADMIN)
def remove(ctx: CommandCtx, host: Host, payload: NoPayload) -> None:
    if not host.removed:
        host._remove()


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
                    id=ev.stream_id,
                    name=d["name"],
                    enrolled_by=d["enrolled_by"],
                    enrolled_at=ev.occurred_at,
                    secret_hash=d["secret_hash"],
                    state="enrolled",
                    version=ev.stream_version,
                )
            )
        else:
            conn.execute(update(t).where(t.c.id == ev.stream_id).values(state="removed", version=ev.stream_version))


module.projection(HostsProjection())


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


def host_is_enrolled(org: Any, host_id: str) -> bool:
    with org.read_engine.connect() as conn:
        row = conn.execute(
            select(org_hosts.c.id).where(org_hosts.c.id == host_id, org_hosts.c.state == "enrolled")
        ).first()
    return row is not None
