"""The org side of storages (V3-D63, storage.md).

- ``storage.Storage``: ``create``, ``update``, ``delete`` (``storage:admin``); events
  ``Created``, ``Updated``, ``Deleted`` readable with ``storage:read`` (reactors follow them).
- **Types** are contributed to the extension point ``storage.types`` as
  :class:`StorageTypeProvider` (the NAS type by this module); a module adding a type requires
  ``storage``::

      module = Module(namespace="storage_ftp", requires=("storage",),
                      contributes={"storage.types": [StorageTypeProvider(FTP, issue)]}, ...)

- **Credentials** (``storage.credentials``): ``storage:use`` on the storage
  (``storage:storage:<id>``, granted per storage); the type's ``issue`` makes them, reading
  the secrets it needs with ``ctx.secret(name)``: callers never need ``secrets:reveal``.
  They carry the caller's member id, which pushes record as the pusher.
- **Member names** (``storage.member_names``, ``storage:read``): who pushed a file, shown by
  name; the storage itself only holds the opaque id.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import JSON, Column, Integer, MetaData, String, Table, delete, insert, select, update
from tgzr.orgs.contract import NoParams, NoPayload, secret_refs
from tgzr.orgs.eventstore import AggregateNotFound
from tgzr.orgs.org.auth import Forbidden
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    EdgeInfo,
    Module,
    ModuleContext,
    OrgAggregate,
    Projection,
    QueryCtx,
    UniqueValue,
    event,
)

from . import contract
from ._version import __version__
from .contract import (
    CreateStorage,
    Credentials,
    CredentialsParams,
    MemberNamesParams,
    StorageRow,
    StorageType,
    TypeRow,
    UpdateStorage,
    storage_object,
)

log = logging.getLogger(__name__)

__all__ = ["NAS_PROVIDER", "StorageTypeProvider", "module", "validate_config"]

PERM_READ = "storage:read"
PERM_USE = "storage:use"
PERM_ADMIN = "storage:admin"
STORAGES_PROJECTION = "storage.storages"
NICE_CLIENT = "tgzr.edge.nice_client"
APP = "tgzr.edge.nice_apps.storage"


@dataclass(frozen=True)
class StorageTypeProvider:
    """A storage type on the org: its contract and how its credentials are issued.

    ``issue(config, ctx, who)`` gets the storage's validated configuration (the type's
    ``config`` model), the storage module's context (``ctx.secret(name)`` reads an org secret)
    and the caller's actor id (to name a broker's session, for the service's audit).
    One way per type: short-lived credentials from the service (a broker), the secret itself
    when the service has nothing short-lived, nothing when the OS decides."""

    type: StorageType
    issue: Callable[[Any, ModuleContext, str], Credentials]


def _nothing(config: Any, ctx: ModuleContext, who: str) -> Credentials:
    return Credentials()


NAS_PROVIDER = StorageTypeProvider(contract.NAS, _nothing)


def edge_requirements(edge: EdgeInfo) -> list[str]:
    """Every member's client gets the Storage app, at the client's own version (V3-D3)."""
    if edge.client_name != NICE_CLIENT:
        return []
    return [f"{APP}=={edge.client_version}"]


module = Module(
    namespace=contract.NAMESPACE,
    version=__version__,  # the lockstep version (V3-D3)
    publisher="platform",
    org_api=">=3.2,<4",
    description="Storages: named places apps move files to and from, typed by modules (V3-D63)",
    migrations=Path(__file__).parent / "migrations",
    org_relations=[contract.MANAGER],
    permissions={
        PERM_READ: {"org": "member"},
        PERM_USE: {contract.OBJECT_TYPE: "user"},  # granted per storage
        PERM_ADMIN: {"org": ["admin", contract.MANAGER.relation]},
        # Storage managers see and grant who uses each storage (org admins hold every permission).
        "access:read": {contract.OBJECT_TYPE: [f"org:self#{contract.MANAGER.relation}"]},
        "access:admin": {contract.OBJECT_TYPE: [f"org:self#{contract.MANAGER.relation}"]},
    },
    access_types={"storage": {"user": ["user", "service", "link", "userset"]}},
    extension_points={"types": StorageTypeProvider},
    contributes={"storage.types": [NAS_PROVIDER]},
    edge_requirements=edge_requirements,
)


# -- types ------------------------------------------------------------------------------------


def providers(ctx: ModuleContext) -> dict[str, StorageTypeProvider]:
    """The installed types by name; two modules giving one name are an error naming both."""
    found: dict[str, StorageTypeProvider] = {}
    for p in ctx.contributions("types"):
        other = found.get(p.type.name)
        if other is not None:
            raise CommandRejected(
                f"two installed modules provide the storage type {p.type.name!r} "
                f"({other.issue.__module__}, {p.issue.__module__}): uninstall one"
            )
        found[p.type.name] = p
    return found


def provider(ctx: ModuleContext, type_name: str) -> StorageTypeProvider:
    found = providers(ctx)
    p = found.get(type_name)
    if p is None:
        known = ", ".join(sorted(found)) or "none"
        raise CommandRejected(
            f"no storage type {type_name!r} is installed (installed: {known}): install the org module "
            "providing it (tgzr.orgs.modules.storage_<type>)"
        )
    return p


def validate_config(ctx: ModuleContext, storage_type: StorageType, config: dict[str, Any]) -> BaseModel:
    """``config`` validated by the type's model; every ``SecretRef`` names an existing secret.
    Raises :class:`CommandRejected` saying what to fix."""
    try:
        model = storage_type.config.model_validate(config)
    except ValidationError as e:
        problems = [f"{'.'.join(str(p) for p in err['loc']) or 'config'}: {err['msg']}" for err in e.errors()]
        raise CommandRejected(f"invalid {storage_type.title} configuration: " + "; ".join(problems)) from None
    for name in secret_refs(storage_type.config):
        ref = getattr(model, name)
        if ref is not None and not ctx.has_secret(ref):
            raise CommandRejected(f"{name}: no secret {ref!r}; create it first (admin UI > Secrets)")
    return model


# -- the aggregate ------------------------------------------------------------------------------


class Storage(OrgAggregate):
    TOPIC = "storage.Storage"

    Created = contract.StorageCreated  # pyright: ignore[reportAssignmentType] - our event replaces the base default, as in entities
    Updated = contract.StorageUpdated
    Deleted = contract.StorageDeleted

    @event(Created)
    def __init__(self, name: str, type: str, config: dict[str, Any], description: str = "") -> None:  # noqa: A002
        self.name, self.type = name, type
        self.config, self.description = dict(config), description
        self.deleted = False

    @event(Updated)
    def _update(self, name: str, type: str, config: dict[str, Any], description: str = "") -> None:  # noqa: A002
        self.config, self.description = dict(config), description

    @event(Deleted)
    def _delete(self, name: str, type: str) -> None:  # noqa: A002
        self.deleted = True


module.aggregate(Storage, read_permission=PERM_READ)


# -- projection -----------------------------------------------------------------------------------

metadata = MetaData()
storages_table = Table(
    "storage_storages",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("name", String(64), nullable=False, unique=True),
    Column("type", String(64), nullable=False),
    Column("config", JSON, nullable=False),
    Column("description", String(500), nullable=False),
    Column("version", Integer, nullable=False),
)
# A log written up to 0.401.3 may give one name to two storages: the first keeps it.
NAMES = UniqueValue(
    storages_table.c.name,
    projection=STORAGES_PROJECTION,
    taken_by=[Storage.Created],
    freed_by=[Storage.Deleted],
)


class StoragesProjection(Projection):
    name = STORAGES_PROJECTION
    metadata = metadata
    event_types = frozenset({Storage.Created.TOPIC, Storage.Updated.TOPIC, Storage.Deleted.TOPIC})

    def handle(self, conn: Any, ev: Any) -> None:
        t = storages_table
        d = ev.data
        row = t.c.id == ev.stream_id
        if ev.event_type == Storage.Deleted.TOPIC:
            conn.execute(delete(t).where(row))
            return
        values = {
            "name": d["name"],
            "type": d["type"],
            "config": d["config"],
            "description": d.get("description", ""),
            "version": ev.stream_version,
        }
        if ev.event_type == Storage.Created.TOPIC:
            if (other := NAMES.other(conn, d["name"], ev.stream_id)) is not None:
                log.warning("storage %s left out: storage %s has the same name", ev.stream_id, other)
                return  # its later events find no row
            conn.execute(insert(t).values(id=ev.stream_id, **values))
        else:
            conn.execute(update(t).where(row).values(**values))


module.projection(StoragesProjection())


def _live(agg: Storage) -> None:
    if agg.deleted:
        raise AggregateNotFound(str(agg.id))


# -- commands ---------------------------------------------------------------------------------------


@module.command(contract.create_storage, aggregate=Storage, permission=PERM_ADMIN)
def create(ctx: CommandCtx, payload: CreateStorage) -> Storage:
    """Define a storage: its type and the type's configuration. Grant it with
    ``access.grant`` on ``storage:storage:<id>`` (relation ``user``)."""
    p = provider(ctx.module, payload.type)
    model = validate_config(ctx.module, p.type, payload.config)
    if ctx.holder_of(NAMES, payload.name) is not None:
        raise CommandRejected(f"a storage named {payload.name!r} exists: update it, or choose another name")
    return Storage(
        name=payload.name, type=payload.type, config=model.model_dump(mode="json"), description=payload.description
    )


@module.command(contract.update_storage, aggregate=Storage, permission=PERM_ADMIN)
def update_storage(ctx: CommandCtx, storage: Storage, payload: UpdateStorage) -> None:
    """Replace a storage's configuration (its name and type stay)."""
    _live(storage)
    p = provider(ctx.module, storage.type)
    config = validate_config(ctx.module, p.type, payload.config).model_dump(mode="json")
    if config != storage.config or payload.description != storage.description:
        storage._update(name=storage.name, type=storage.type, config=config, description=payload.description)


@module.command(contract.delete_storage, aggregate=Storage, permission=PERM_ADMIN)
def delete_storage(ctx: CommandCtx, storage: Storage, payload: NoPayload) -> None:
    """Delete a storage (its files stay where they are); the name becomes free."""
    _live(storage)
    storage._delete(name=storage.name, type=storage.type)


# -- queries ----------------------------------------------------------------------------------------


@module.query(contract.storages, permission=PERM_READ, projections=(STORAGES_PROJECTION,))
def storages_query(ctx: QueryCtx, params: NoParams) -> list[StorageRow]:
    """The storages (live ones), by name."""
    t = storages_table
    return [
        StorageRow(id=r.id, name=r.name, type=r.type, config=dict(r.config), description=r.description)
        for r in ctx.conn.execute(select(t).order_by(t.c.name))
    ]


@module.query(contract.types, permission=PERM_READ)
def types_query(ctx: QueryCtx, params: NoParams) -> list[TypeRow]:
    """The installed storage types, with the JSON Schemas of their configurations."""
    return [
        TypeRow(
            name=p.type.name,
            title=p.type.title,
            description=p.type.description,
            config_schema=p.type.config.model_json_schema(),
            client_schema=p.type.client.model_json_schema(),
        )
        for p in sorted(providers(ctx.module).values(), key=lambda p: p.type.title.lower())
    ]


@module.query(contract.credentials, permission=PERM_READ, projections=(STORAGES_PROJECTION,))
def credentials_query(ctx: QueryCtx, params: CredentialsParams) -> Credentials:
    """Credentials for one storage, issued by its type for the caller (``storage:use`` on
    the storage). Keep them in memory only."""
    t = storages_table
    row = ctx.conn.execute(select(t).where(t.c.name == params.name)).first()
    if row is None:
        raise AggregateNotFound(f"no storage {params.name!r}")
    obj = storage_object(row.id)
    if not ctx.module.allows(ctx.principal, PERM_USE, obj):
        raise Forbidden(PERM_USE, obj)
    p = provider(ctx.module, row.type)
    model = validate_config(ctx.module, p.type, dict(row.config))
    issued = p.issue(model, ctx.module, ctx.principal.actor)
    return issued.model_copy(update={"member_id": ctx.module.member_id(ctx.principal)})


@module.query(contract.member_names, permission=PERM_READ)
def member_names_query(ctx: QueryCtx, params: MemberNamesParams) -> dict[str, str]:
    """Display names of members by id (who pushed a file): never emails; an erased member
    shows as ``(erased)``, an unknown id is left out."""
    return ctx.module.member_names(params.ids)
