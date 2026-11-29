"""Built-in ``org`` module: service principals (V3-D12, V3-D55, identity.md).

A service (reactor, integration, automation) is an ``org.Service`` aggregate:
registered with the IdP client it authenticates with (client credentials),
given roles like a member (relations from M3), rotated and removed. Services
are event-sourced like members; they replace V2's org API tokens.

* Every command needs ``org:services:admin``. An admin may only grant roles
  whose permissions they hold themselves.
* **Credentials issued by the org (V3-D55):** a service registered with the
  issuer ``tgzr-org`` gets ``CredentialIssued {secret_hash}``; it exchanges the
  secret at ``POST /services/token`` for org-signed service tokens. Services
  registered with an IdP client (V3-D12) keep working, deprecated.
* A token whose ``(iss, sub)`` is an active service's resolves to a
  ``service`` principal (:mod:`tgzr.orgs.org.auth`). A removed service is
  refused at once: authentication reads the services projection.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy import JSON, Column, Engine, Index, Integer, MetaData, String, Table, delete, insert, select, update
from sqlalchemy.exc import SQLAlchemyError
from tgzr.orgs.contract import NoParams
from tgzr.orgs.contract.builtins import services as contract
from tgzr.orgs.contract.builtins.services import (
    IssueCredential,
    RegisterService,
    RotateService,
    ServiceRow,
    SetServiceRoles,
)
from tgzr.orgs.org.auth import PERM_SERVICES_ADMIN, PERM_SERVICES_READ
from tgzr.orgs.org.builtin.roles import _check_cap, module
from tgzr.orgs.org.modules import CommandCtx, CommandRejected, NoPayload, OrgAggregate, Projection, QueryCtx, event
from tgzr.orgs.org.projections import projection_positions

SERVICES_PROJECTION = "org.services"

services_md = MetaData()
org_services = Table(
    "org_services",
    services_md,
    Column("id", String(64), primary_key=True),
    Column("name", String(200), nullable=False),
    Column("description", String(1000), nullable=False),
    Column("issuer", String(500), nullable=False),
    Column("client_id", String(255), nullable=False),
    Column("subject", String(255), nullable=False),
    Column("roles", JSON, nullable=False),
    Column("state", String(16), nullable=False),  # active, removed
    Column("rotated_at", String(40), nullable=True),
    Column("version", Integer, nullable=False),
    Index("ix_org_services_identity", "issuer", "subject"),
)
# V3-D55: the SHA-256 of the secret of a credential issued by the org (a table of its own,
# so existing orgs get it without a migration).
org_service_credentials = Table(
    "org_service_credentials",
    services_md,
    Column("service_id", String(64), primary_key=True),
    Column("secret_hash", String(64), nullable=False),
    Column("issued_at", String(40), nullable=False),
)


class Service(OrgAggregate):
    TOPIC = "org.Service"

    class Registered(OrgAggregate.Created):
        TOPIC = "org.Service.Registered"
        name: str
        description: str
        issuer: str
        client_id: str
        subject: str
        roles: list[str]

    class RolesSet(OrgAggregate.Event):
        TOPIC = "org.Service.RolesSet"
        roles: list[str]

    class Rotated(OrgAggregate.Event):
        TOPIC = "org.Service.Rotated"
        client_id: str

    class Removed(OrgAggregate.Event):
        TOPIC = "org.Service.Removed"

    class CredentialIssued(OrgAggregate.Event):
        TOPIC = "org.Service.CredentialIssued"
        secret_hash: str

    @event(Registered)
    def __init__(
        self, name: str, description: str, issuer: str, client_id: str, subject: str, roles: list[str]
    ) -> None:
        self.name = name
        self.issuer = issuer
        self.client_id = client_id
        self.subject = subject
        self.roles = list(roles)
        self.removed = False

    @event(RolesSet)
    def _set_roles(self, roles: list[str]) -> None:
        self.roles = list(roles)

    @event(Rotated)
    def _rotated(self, client_id: str) -> None:
        self.client_id = client_id

    @event(Removed)
    def _remove(self) -> None:
        self.removed = True

    @event(CredentialIssued)
    def _issued(self, secret_hash: str) -> None:
        pass


module.aggregate(Service, read_permission=PERM_SERVICES_READ)


def _role_permissions(ctx: CommandCtx, roles: list[str]) -> list[str]:
    org = ctx.module.org
    return sorted(org.roles.permissions_for(frozenset(roles))) if org is not None else []


def _active_with_identity(ctx: CommandCtx, issuer: str, subject: str) -> bool:
    with ctx.module.read_connection() as conn:
        row = conn.execute(
            select(org_services.c.id).where(
                org_services.c.issuer == issuer, org_services.c.subject == subject, org_services.c.state == "active"
            )
        ).first()
    return row is not None


@module.command(contract.register_service, aggregate=Service, permission=PERM_SERVICES_ADMIN)
def register(ctx: CommandCtx, payload: RegisterService) -> Service:
    """Record a service and the IdP client it authenticates with."""
    _check_cap(ctx, _role_permissions(ctx, payload.roles))
    subject = payload.subject or payload.client_id
    if _active_with_identity(ctx, payload.issuer, subject):
        raise CommandRejected(f"a service already uses client {subject!r} of {payload.issuer}")
    return Service(
        name=payload.name,
        description=payload.description,
        issuer=payload.issuer,
        client_id=payload.client_id,
        subject=subject,
        roles=sorted(set(payload.roles)),
    )


@module.command(contract.set_service_roles, aggregate=Service, permission=PERM_SERVICES_ADMIN)
def set_roles(ctx: CommandCtx, svc: Service, payload: SetServiceRoles) -> None:
    if svc.removed:
        raise CommandRejected("service is removed")
    _check_cap(ctx, _role_permissions(ctx, payload.roles + svc.roles))
    roles = sorted(set(payload.roles))
    if roles != sorted(svc.roles):
        svc._set_roles(roles=roles)


@module.command(contract.rotate_service, aggregate=Service, permission=PERM_SERVICES_ADMIN)
def rotate(ctx: CommandCtx, svc: Service, payload: RotateService) -> None:
    """Record that the client's secret was rotated (and its new id, if any)."""
    if svc.removed:
        raise CommandRejected("service is removed")
    svc._rotated(client_id=payload.client_id)


@module.command(contract.issue_credential, aggregate=Service, permission=PERM_SERVICES_ADMIN)
def issue_credential(ctx: CommandCtx, svc: Service, payload: IssueCredential) -> None:
    """A credential issued by the org (V3-D55); the previous one stops working."""
    from tgzr.orgs.org.service_tokens import ORG_ISSUER

    if svc.removed:
        raise CommandRejected("service is removed")
    if svc.issuer != ORG_ISSUER:
        raise CommandRejected("this service authenticates with an IdP client: rotate its secret at the IdP")
    svc._issued(secret_hash=payload.secret_hash)


@module.command(contract.remove_service, aggregate=Service, permission=PERM_SERVICES_ADMIN)
def remove(ctx: CommandCtx, svc: Service, payload: NoPayload) -> None:
    """Refuse the service's tokens from now on (the IdP client is deleted by the adapter)."""
    if not svc.removed:
        svc._remove()


class ServicesProjection(Projection):
    name = SERVICES_PROJECTION
    metadata = services_md
    event_types = frozenset(
        {
            Service.Registered.TOPIC,
            Service.RolesSet.TOPIC,
            Service.Rotated.TOPIC,
            Service.Removed.TOPIC,
            Service.CredentialIssued.TOPIC,
        }
    )

    def handle(self, conn, ev) -> None:
        t = org_services
        row = t.c.id == ev.aggregate_id
        v = ev.aggregate_version
        match ev.event_type:
            case "org.Service.Registered":
                d = ev.data
                conn.execute(
                    insert(t).values(
                        id=ev.aggregate_id,
                        name=d["name"],
                        description=d.get("description", ""),
                        issuer=d["issuer"],
                        client_id=d["client_id"],
                        subject=d["subject"],
                        roles=list(d["roles"]),
                        state="active",
                        version=v,
                    )
                )
            case "org.Service.RolesSet":
                conn.execute(update(t).where(row).values(roles=list(ev.data["roles"]), version=v))
            case "org.Service.Rotated":
                conn.execute(
                    update(t)
                    .where(row)
                    .values(client_id=ev.data["client_id"], rotated_at=ev.occurred_at.isoformat(), version=v)
                )
            case "org.Service.Removed":
                conn.execute(update(t).where(row).values(state="removed", version=v))
            case "org.Service.CredentialIssued":
                c = org_service_credentials
                conn.execute(delete(c).where(c.c.service_id == ev.aggregate_id))
                conn.execute(
                    insert(c).values(
                        service_id=ev.aggregate_id,
                        secret_hash=ev.data["secret_hash"],
                        issued_at=ev.occurred_at.isoformat(),
                    )
                )
                conn.execute(update(t).where(row).values(rotated_at=ev.occurred_at.isoformat(), version=v))


module.projection(ServicesProjection())


@module.query(contract.list_services, permission=PERM_SERVICES_READ)
def services_query(ctx: QueryCtx, params: NoParams) -> list[ServiceRow]:
    from tgzr.orgs.org.service_tokens import ORG_ISSUER

    rows = ctx.conn.execute(select(org_services).order_by(org_services.c.name)).mappings().all()
    fields = [k for k in ServiceRow.model_fields if k != "org_issued"]
    return [ServiceRow(**{k: r[k] for k in fields}, org_issued=r["issuer"] == ORG_ISSUER) for r in rows]


# -- the in-memory registry authentication reads --------------------------------------


@dataclass(frozen=True)
class ServiceRecord:
    id: str
    name: str
    issuer: str
    subject: str
    client_id: str
    roles: tuple[str, ...]


class ServiceBook:
    """Active services by ``(issuer, subject)``, reloaded when the projection moves."""

    def __init__(self, engine: Engine | None = None, ttl: float = 1.0):
        self._engine = engine
        self._ttl = ttl
        self._lock = threading.Lock()
        self._checked_at = 0.0
        self._position = -1
        self._by_identity: dict[tuple[str, str], ServiceRecord] = {}
        self._removed: set[tuple[str, str]] = set()
        self._by_id: dict[str, ServiceRecord] = {}
        self._secret_hashes: dict[str, str] = {}  # service id -> its org-issued credential's hash

    @property
    def position(self) -> int:
        return self._position

    def by_identity(self, issuer: str, subject: str) -> ServiceRecord | None:
        if self._engine is not None and time.monotonic() - self._checked_at >= self._ttl:
            self.refresh()
        return self._by_identity.get((issuer, subject))

    def by_id(self, service_id: str) -> ServiceRecord | None:
        """An active service by id (the ``sub`` of a service token, V3-D55)."""
        if self._engine is not None and time.monotonic() - self._checked_at >= self._ttl:
            self.refresh()
        return self._by_id.get(service_id)

    def check_credential(self, client_id: str, secret: str) -> ServiceRecord | None:
        """The active org-issued service whose credential this is (V3-D55), or None."""
        from tgzr.orgs.org.service_tokens import ORG_ISSUER, secret_matches

        rec = self.by_identity(ORG_ISSUER, client_id)
        if rec is None or not secret_matches(secret, self._secret_hashes.get(rec.id)):
            return None
        return rec

    def is_removed(self, issuer: str, subject: str) -> bool:
        """A removed service's client (and no active one with the same identity)."""
        self.by_identity(issuer, subject)
        return (issuer, subject) in self._removed and (issuer, subject) not in self._by_identity

    def refresh(self, *_: Any) -> None:
        if self._engine is None or not self._lock.acquire(blocking=False):
            return
        try:
            self._checked_at = time.monotonic()
            with self._engine.connect() as conn:
                pos = conn.execute(
                    select(projection_positions.c.position).where(projection_positions.c.name == SERVICES_PROJECTION)
                ).scalar_one_or_none()
                if pos is None or pos <= self._position:
                    return
                rows = conn.execute(select(org_services)).all()
                creds = {r.service_id: r.secret_hash for r in conn.execute(select(org_service_credentials))}
            self._by_identity = {
                (r.issuer, r.subject): ServiceRecord(r.id, r.name, r.issuer, r.subject, r.client_id, tuple(r.roles))
                for r in rows
                if r.state == "active"
            }
            self._removed = {(r.issuer, r.subject) for r in rows if r.state == "removed"}
            self._by_id = {rec.id: rec for rec in self._by_identity.values()}
            self._secret_hashes = creds
            self._position = int(pos)
        except SQLAlchemyError:
            pass
        finally:
            self._lock.release()
