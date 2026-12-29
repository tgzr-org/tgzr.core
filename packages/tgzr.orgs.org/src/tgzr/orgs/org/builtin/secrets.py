"""Built-in ``secrets`` module: named secret values, granted per secret (V3-D62, secrets.md).

* ``secrets.Secret`` (uuid id): ``create``, ``set_value`` (rotation), ``delete``; its events
  are readable with ``secrets:admin`` only.
* Each value is a personal field whose data subject is a new id per value
  (``value_id``). A reaction erases the key of the value an event replaces, so a rotated or
  deleted value cannot be read anywhere, the log included.
* The projection ``secrets.secrets`` keeps names and descriptions, never a value:
  :func:`read_value` reads the current value from the secret's events (decrypted on read).
* Access: object type ``secret`` (``secret:<id>``), relation ``user``, granted with
  ``access.grant``; ``secrets:reveal`` is checked on it.
* Module code on the org reads a value with ``ctx.module.secret(name)`` (no grant checked:
  modules are trusted code), for brokers (V3-D63).
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import BigInteger, Column, DateTime, MetaData, String, Table, delete, insert, select, update
from tgzr.orgs.contract import NoParams, NoPayload, OrgRelationRef
from tgzr.orgs.contract.builtins import secrets as contract
from tgzr.orgs.contract.builtins.secrets import (
    CreateSecret,
    RevealedSecret,
    RevealParams,
    SecretRow,
    SetSecretValue,
    secret_object,
)
from tgzr.orgs.eventstore import AggregateNotFound, EventFilter
from tgzr.orgs.org.auth import AUTHENTICATED, Forbidden
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    Module,
    OrgAggregate,
    Projection,
    QueryCtx,
    ReactionCtx,
    StoredEvent,
    UniqueValue,
    event,
)

log = logging.getLogger(__name__)

NAMESPACE = "secrets"
PERM_READ = "secrets:read"
PERM_REVEAL = "secrets:reveal"
PERM_ADMIN = "secrets:admin"
SECRETS_PROJECTION = "secrets.secrets"

# V3-D84: who manages secrets without being an org admin. No one reads secrets' names by
# default: which group reads which secret is to be designed (owner, 2026-12-24).
MANAGER = OrgRelationRef(
    NAMESPACE,
    "manager",
    title="Secret managers",
    description="Create, change and delete secrets, and grant who reveals each one.",
)

module = Module(
    namespace=NAMESPACE,
    version="1.0.0",
    publisher="tgzr.orgs.org",
    description="Named secret values, granted per secret (V3-D62, built in)",
    org_relations=[MANAGER],
    permissions={
        PERM_READ: {"org": ["admin", MANAGER.relation]},  # names and descriptions, never values
        PERM_REVEAL: {"secret": "user"},  # granted per secret; org admins hold every permission
        PERM_ADMIN: {"org": ["admin", MANAGER.relation]},
    },
)


class Secret(OrgAggregate):
    """A named secret. Its state never holds the value (the log does, encrypted)."""

    TOPIC = "secrets.Secret"

    Created = contract.SecretCreated
    ValueSet = contract.SecretValueSet
    Deleted = contract.SecretDeleted

    @event(Created)
    def __init__(self, name: str, description: str, value_id: str, value: Any) -> None:
        self.name = name
        self.description = description
        self.value_id = value_id
        self.deleted = False

    @event(ValueSet)
    def _set_value(self, value_id: str, replaces: str, value: Any) -> None:
        self.value_id = value_id

    @event(Deleted)
    def _delete(self, name: str, value_id: str) -> None:
        self.deleted = True


module.aggregate(Secret, read_permission=PERM_ADMIN)


# -- projection: names, never values ---------------------------------------------------------

metadata = MetaData()
secrets_table = Table(
    "secrets_secrets",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("name", String(100), nullable=False, unique=True),
    Column("description", String(500), nullable=False),
    Column("value_id", String(36), nullable=False),
    Column("changed_by", String, nullable=True),
    Column("changed_at", DateTime(timezone=True), nullable=True),
    Column("position", BigInteger, nullable=False),
)
# A log written up to 0.401.3 may give one name to two secrets: the first keeps it.
NAMES = UniqueValue(
    secrets_table.c.name,
    projection=SECRETS_PROJECTION,
    taken_by=[Secret.Created],
    freed_by=[Secret.Deleted],
)


class SecretsProjection(Projection):
    name = SECRETS_PROJECTION
    metadata = metadata
    event_types = frozenset({Secret.Created.TOPIC, Secret.ValueSet.TOPIC, Secret.Deleted.TOPIC})

    def handle(self, conn: Any, ev: Any) -> None:
        t = secrets_table
        d = ev.data
        row = t.c.id == ev.stream_id
        changed = {"changed_by": ev.actor, "changed_at": ev.occurred_at, "position": ev.position}
        if ev.event_type == Secret.Created.TOPIC:
            if (other := NAMES.other(conn, d["name"], ev.stream_id)) is not None:
                # Its later events find no row; deleting it by its id erases its value.
                log.warning("secret %s left out: secret %s has the same name", ev.stream_id, other)
                return
            conn.execute(
                insert(t).values(
                    id=ev.stream_id,
                    name=d["name"],
                    description=d.get("description", ""),
                    value_id=d["value_id"],
                    **changed,
                )
            )
        elif ev.event_type == Secret.ValueSet.TOPIC:
            conn.execute(update(t).where(row).values(value_id=d["value_id"], **changed))
        else:
            conn.execute(delete(t).where(row))


module.projection(SecretsProjection())


def find(org: Any, name: str) -> Any:
    """The live secret named ``name`` (a projection row), or None."""
    t = secrets_table
    with org.read_engine.connect() as conn:
        return conn.execute(select(t).where(t.c.name == name)).first()


def read_value(org: Any, name: str) -> str:
    """The current value of ``name``, read from the secret's events (the log decrypts it).
    Raises :class:`CommandRejected` naming a missing secret."""
    row = find(org, name)
    if row is None:
        raise CommandRejected(f"no secret {name!r}: an org admin creates it (Secrets)")
    found = org.store.read(
        after=0,
        limit=10_000,
        filter=EventFilter.of(stream_ids=[row.id], event_types=[Secret.Created.TOPIC, Secret.ValueSet.TOPIC]),
    )
    value = found[-1].data.get("value") if found else None
    if not isinstance(value, str):
        raise CommandRejected(f"secret {name!r} has no readable value (being rotated or deleted): try again")
    return value


def _live(agg: Secret) -> None:
    if agg.deleted:
        raise AggregateNotFound(str(agg.id))


# -- commands -------------------------------------------------------------------------------


@module.command(contract.create_secret, aggregate=Secret, permission=PERM_ADMIN)
def create(ctx: CommandCtx, payload: CreateSecret) -> Secret:
    """Create a secret; grant it per secret (``access.grant`` on ``secret:<id>``, relation ``user``)."""
    if ctx.holder_of(NAMES, payload.name) is not None:
        raise CommandRejected(f"a secret named {payload.name!r} exists: set its value, or choose another name")
    return Secret(name=payload.name, description=payload.description, value_id=str(uuid.uuid4()), value=payload.value)


@module.command(contract.set_secret_value, aggregate=Secret, permission=PERM_ADMIN)
def set_value(ctx: CommandCtx, secret: Secret, payload: SetSecretValue) -> None:
    """Rotate: the new value replaces the old one, which can no longer be read."""
    _live(secret)
    secret._set_value(value_id=str(uuid.uuid4()), replaces=secret.value_id, value=payload.value)


@module.command(contract.delete_secret, aggregate=Secret, permission=PERM_ADMIN)
def delete_secret(ctx: CommandCtx, secret: Secret, payload: NoPayload) -> None:
    """Delete: the value can no longer be read; the name becomes free."""
    _live(secret)
    secret._delete(name=secret.name, value_id=secret.value_id)


@module.reaction(Secret.ValueSet.TOPIC, Secret.Deleted.TOPIC, name="erase_values")
def erase_values(ctx: ReactionCtx, ev: StoredEvent) -> None:
    """Erase the key of the value an event replaces (crypto-shredding, D28): no projection
    holds a value, so nothing is rebuilt (unlike ``Org.erase_subject``)."""
    org = ctx.module.org
    subject = ev.data["replaces"] if ev.event_type == Secret.ValueSet.TOPIC else ev.data["value_id"]
    if org.keystore is None:  # pragma: no cover - the org refuses to start without one
        raise RuntimeError("the org has no key store (master_key): secret values cannot be erased")
    org.keystore.erase(subject)
    org._purge_deleted_storage([])


# -- queries --------------------------------------------------------------------------------


@module.query(contract.list_secrets, permission=PERM_READ, projections=(SECRETS_PROJECTION,))
def list_query(ctx: QueryCtx, params: NoParams) -> list[SecretRow]:
    """The secrets, without their values."""
    t = secrets_table
    rows = ctx.conn.execute(select(t).order_by(t.c.name))
    return [
        SecretRow(id=r.id, name=r.name, description=r.description, changed_by=r.changed_by, changed_at=r.changed_at)
        for r in rows
    ]


@module.query(contract.reveal_secret, permission=AUTHENTICATED, projections=(SECRETS_PROJECTION,))
def reveal_query(ctx: QueryCtx, params: RevealParams) -> RevealedSecret:
    """A secret's value, for those granted on it (``secrets:reveal`` on ``secret:<id>``).
    Keep it in memory only."""
    org = ctx.module.org
    row = find(org, params.name)
    if row is None:
        raise AggregateNotFound(f"no secret {params.name!r}")
    obj = secret_object(row.id)
    if not ctx.module.allows(ctx.principal, PERM_REVEAL, obj):
        raise Forbidden(PERM_REVEAL, obj)
    return RevealedSecret(name=params.name, value=read_value(org, params.name))
