"""Built-in ``settings`` module: settings inherited down the entity tree (V3-D49, settings.md).

* Modules declare **keys** (``Module(settings=[SettingsKey(ref, title=...)])``): a
  name ``<namespace>.<name>`` and a pydantic model whose fields all have defaults.
* **Values:** one ``settings.Value`` stream per (entity or org root, key):
  ``Set {entity_id, key, values, message}`` (the given fields) and
  ``Unset {entity_id, key, fields, message}`` (back to inherited).
* **The fold:** the model's defaults, the org root, each ancestor from the root
  down, the entity; per top-level field, the closest level wins. A stored value
  that no longer validates, or a field no longer in the model, is skipped and
  reported.
* **Permissions:** a key's ``read`` / ``write`` permission, else ``settings:read``
  (entity viewer, org member) and ``settings:write`` (entity manager, org admin),
  checked on the level's object (``entity:<id>``, ``org:self``).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Column, DateTime, Integer, MetaData, String, Table, delete, insert, select, update
from tgzr.orgs.contract import NoParams
from tgzr.orgs.contract.builtins import settings as contract
from tgzr.orgs.contract.builtins.settings import (
    EffectiveManyParams,
    EffectiveParams,
    EffectiveSettings,
    FieldSource,
    IgnoredField,
    KeyRow,
    LevelRow,
    LevelsParams,
    OverrideRow,
    OverridesParams,
    SetSettings,
    UnsetSettings,
)
from tgzr.orgs.contract.cascading import entry_sources, fold_levels
from tgzr.orgs.org.auth import AUTHENTICATED, Forbidden
from tgzr.orgs.org.builtin.entities import tree as entities_tree
from tgzr.orgs.org.levels import ORG_ROOT, chain, level_labels, level_name, validate_fields
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    Module,
    OrgAggregate,
    Projection,
    QueryCtx,
    event,
)
from tgzr.orgs.org.modules.api import SettingsKey

PERM_READ = "settings:read"
PERM_WRITE = "settings:write"
VALUES_PROJECTION = "settings.values"

module = Module(
    namespace="settings",
    version="1.0.0",
    publisher="platform",
    description="Settings declared by modules, inherited down the entity tree (V3-D49)",
    permissions={
        PERM_READ: {"entity": "viewer", "org": "member"},
        PERM_WRITE: {"entity": "manager", "org": "admin"},
    },
)

_NS = uuid.UUID("0c6f7f2e-6a0e-4d6c-9a43-5c1f0b8d6e21")


def value_stream_id(entity_id: str | None, key: str) -> str:
    return str(uuid.uuid5(_NS, f"value|{entity_id or ORG_ROOT}|{key}"))


def _object(entity_id: str | None) -> str:
    return f"entity:{entity_id}" if entity_id else ORG_ROOT


def _on(ctx: Any, payload: Any, aggregate_id: str | None) -> str:
    return _object(payload.entity_id)


# -- the keys the loaded modules declare -------------------------------------------------


def declared_keys(org: Any) -> dict[str, SettingsKey]:
    keys: dict[str, SettingsKey] = {}
    for lm in org.registry.modules.values():
        for key in getattr(lm.module, "settings", ()) or ():
            keys[key.name] = key
    return keys


def _key(ctx: Any, name: str) -> SettingsKey:
    key = declared_keys(ctx.module.org).get(name)
    if key is None:
        raise CommandRejected(f"unknown settings key {name!r} (its module is not installed, or never declared it)")
    return key


def _require(ctx: Any, permission: str, entity_id: str | None) -> None:
    obj = _object(entity_id)
    if not ctx.module.allows(ctx.principal, permission, obj):
        raise Forbidden(permission, obj)


# -- the aggregate --------------------------------------------------------------------------


class Value(OrgAggregate):
    TOPIC = "settings.Value"

    entity_id: str | None = None
    key: str = ""
    values: dict[str, Any] = {}

    class Set(OrgAggregate.Event):
        TOPIC = "settings.Value.Set"
        entity_id: str | None
        key: str
        values: dict[str, Any]
        message: str = ""

    class Unset(OrgAggregate.Event):
        TOPIC = "settings.Value.Unset"
        entity_id: str | None
        key: str
        fields: list[str]
        message: str = ""

    def access_object(self) -> str:
        return _object(self.entity_id)

    @event(Set)
    def _set(self, entity_id: str | None, key: str, values: dict[str, Any], message: str) -> None:
        self.entity_id, self.key = entity_id, key
        self.values = {**(self.values or {}), **values}

    @event(Unset)
    def _unset(self, entity_id: str | None, key: str, fields: list[str], message: str) -> None:
        self.entity_id, self.key = entity_id, key
        self.values = {k: v for k, v in (self.values or {}).items() if k not in fields}


module.aggregate(Value, read_permission=PERM_READ)


def _load_or_blank(ctx: CommandCtx, stream_id: str) -> Value:
    from tgzr.orgs.eventstore import AggregateNotFound

    try:
        return ctx.load(Value, stream_id)
    except AggregateNotFound:
        return Value.blank(stream_id)


def _check_level(ctx: CommandCtx, key: SettingsKey, entity_id: str | None) -> None:
    """The entity exists; a key with ``levels="top_level"`` (the org root and its direct
    children, whatever their type) is set on the org root or
    a top-level entity (its parent from its events: always current, moves included)."""
    if entity_id is None:
        return
    if key.levels == "org":
        raise CommandRejected(f"{key.name} is set for the whole organization only")
    from tgzr.orgs.eventstore import EventFilter

    types = ["entities.Entity.Created"] + (["entities.Entity.Moved"] if key.levels == "top_level" else [])
    found = ctx.module.read_events(
        after=0, limit=100_000, filter=EventFilter.of(event_types=types, stream_ids=[entity_id])
    )
    if not found:
        raise CommandRejected(f"no entity {entity_id}")
    if key.levels == "top_level" and found[-1].data.get("parent_id") is not None:
        raise CommandRejected(f"{key.name} is set on the org root or on a top-level entity only")


def _check_values(ctx: CommandCtx, key: SettingsKey, values: Mapping[str, Any]) -> None:
    """The key's own ``check`` on what the level holds after the change."""
    if key.check is not None and values:
        key.check(ctx.module.org.commands.module_context(key.ref.namespace), dict(values))


@module.command(contract.set_settings, aggregate=Value, permission=AUTHENTICATED, on=_on, creates=True)
def set_values(ctx: CommandCtx, payload: SetSettings) -> Value:
    """Set some fields of a key at one level (the others keep what they were)."""
    key = _key(ctx, payload.key)
    _require(ctx, key.write or PERM_WRITE, payload.entity_id)
    _check_level(ctx, key, payload.entity_id)
    values = validate_fields(key.model, payload.values)
    agg = _load_or_blank(ctx, value_stream_id(payload.entity_id, payload.key))
    _check_values(ctx, key, {**(agg.values or {}), **values})
    if values and any(agg.values.get(k, object()) != v for k, v in values.items()):
        agg._set(entity_id=payload.entity_id, key=payload.key, values=values, message=payload.message)
    return agg


@module.command(contract.unset_settings, aggregate=Value, permission=AUTHENTICATED, on=_on, creates=True)
def unset_values(ctx: CommandCtx, payload: UnsetSettings) -> Value:
    """Give some fields back to the level above."""
    key = _key(ctx, payload.key)
    _require(ctx, key.write or PERM_WRITE, payload.entity_id)
    agg = _load_or_blank(ctx, value_stream_id(payload.entity_id, payload.key))
    present = [f for f in payload.fields if f in (agg.values or {})]
    _check_values(ctx, key, {k: v for k, v in (agg.values or {}).items() if k not in present})
    if present:
        agg._unset(entity_id=payload.entity_id, key=payload.key, fields=present, message=payload.message)
    return agg


# -- projection -------------------------------------------------------------------------

metadata = MetaData()
values_table = Table(
    "settings_values",
    metadata,
    Column("level", String(64), primary_key=True),  # an entity id, or "org:self"
    Column("key", String(200), primary_key=True),
    Column("data", JSON, nullable=False),  # the raw values set at this level
    Column("changed_by", String, nullable=True),
    Column("changed_at", DateTime(timezone=True), nullable=True),
    Column("version", Integer, nullable=False),
)


class ValuesProjection(Projection):
    name = VALUES_PROJECTION
    metadata = metadata
    event_types = frozenset({Value.Set.TOPIC, Value.Unset.TOPIC})

    def handle(self, conn: Any, ev: Any) -> None:
        t = values_table
        d = ev.data
        level = d.get("entity_id") or ORG_ROOT
        where = (t.c.level == level) & (t.c.key == d["key"])
        row = conn.execute(select(t.c.data).where(where)).first()
        current = dict(row[0]) if row is not None else {}
        if ev.event_type == Value.Set.TOPIC:
            current.update(d["values"])
        else:
            current = {k: v for k, v in current.items() if k not in d["fields"]}
        values = {
            "data": current,
            "changed_by": ev.actor,
            "changed_at": ev.occurred_at,
            "version": ev.stream_version,
        }
        if row is None:
            conn.execute(insert(t).values(level=level, key=d["key"], **values))
        elif current:
            conn.execute(update(t).where(where).values(**values))
        else:
            conn.execute(delete(t).where(where))


module.projection(ValuesProjection())


# -- the fold ---------------------------------------------------------------------------------
# The chain of levels and the fold are shared with other modules (module API 2.3):
# tgzr.orgs.org.levels and tgzr.orgs.contract.cascading.fold_levels.


def _chain(conn: Any, entity_id: str | None) -> list[str]:
    """The levels from the most general: the org root, the ancestors, the entity."""
    return chain(conn, entity_id)


def _labels(ctx: QueryCtx, ids: Sequence[str]) -> dict[str, str]:
    """Each entity level's code, when the caller may read it."""
    return level_labels(ctx, ids, "entities:read")


def _raw(ctx: QueryCtx, levels: Sequence[str], key: str) -> dict[str, Any]:
    t = values_table
    rows = ctx.conn.execute(select(t).where(t.c.key == key, t.c.level.in_(list(levels))))
    return {r.level: r for r in rows}


def _effective(
    key: SettingsKey, entity_id: str | None, levels: Sequence[str], raw: Mapping[str, Any], labels: Mapping[str, str]
) -> EffectiveSettings:
    held = [(lvl, dict(raw[lvl].data)) for lvl in levels if lvl in raw]
    effective, sources, ignored = fold_levels(key.model, held)
    readable = set(labels) | {ORG_ROOT}

    def source(lvl: str) -> FieldSource:
        return FieldSource(level=lvl if lvl in readable else None, label=level_name(lvl, labels))

    return EffectiveSettings(
        key=key.name,
        entity_id=entity_id,
        values=effective.model_dump(mode="json"),
        sources={name: source(lvl) for name, lvl in sources.items()},
        ignored=[
            IgnoredField(level=lvl if lvl in readable else None, label=level_name(lvl, labels), field=f, reason=why)
            for lvl, f, why in ignored
        ],
        entry_sources={
            name: {entry: source(lvl) for entry, lvl in entries.items()}
            for name, entries in entry_sources(key.model, held).items()
        },
    )


@module.query(contract.settings_keys, permission=AUTHENTICATED)
def keys_query(ctx: QueryCtx, params: NoParams) -> list[KeyRow]:
    """Every declared key, with its model's JSON Schema."""
    return [
        KeyRow(
            name=k.name,
            title=k.title,
            description=k.description,
            module=k.name.split(".", 1)[0],
            schema=k.model.model_json_schema(),
            read=k.read or PERM_READ,
            write=k.write or PERM_WRITE,
            levels=k.levels,
        )
        for k in sorted(declared_keys(ctx.module.org).values(), key=lambda k: k.name)
    ]


@module.query(contract.effective_settings, permission=AUTHENTICATED, projections=(VALUES_PROJECTION,))
def effective_query(ctx: QueryCtx, params: EffectiveParams) -> EffectiveSettings:
    """A key's effective values for an entity (or the org root), and where each field comes from."""
    key = _key(ctx, params.key)
    _require(ctx, key.read or PERM_READ, params.entity_id)
    levels = _chain(ctx.conn, params.entity_id)
    return _effective(key, params.entity_id, levels, _raw(ctx, levels, params.key), _labels(ctx, levels))


@module.query(contract.effective_many, permission=AUTHENTICATED, projections=(VALUES_PROJECTION,))
def effective_many_query(ctx: QueryCtx, params: EffectiveManyParams) -> list[EffectiveSettings]:
    """A key's effective values for many entities (a table of entities), one answer per entity,
    in the order given; an entity the caller may not read the key on, or that does not exist,
    is left out. Reads each level once."""
    key = _key(ctx, params.key)
    t = entities_tree
    wanted = list(dict.fromkeys(params.entity_ids))
    allowed = set(
        ctx.conn.execute(select(t.c.id).where(t.c.id.in_(wanted), ctx.visible(t.c.id, key.read or PERM_READ))).scalars()
    )
    chains = {e: _chain(ctx.conn, e) for e in wanted if e in allowed}
    every = list(dict.fromkeys(lvl for levels in chains.values() for lvl in levels))
    raw = _raw(ctx, every, params.key)
    labels = _labels(ctx, every)
    return [_effective(key, e, levels, raw, labels) for e, levels in chains.items()]


def _actor_names(ctx: QueryCtx, actors: Sequence[str]) -> dict[str, str]:
    """Event actors (``<issuer>|<subject>``) that are members -> their display names."""
    from tgzr.orgs.org.auth import Principal

    members: dict[str, str] = {}
    for actor in set(actors):
        issuer, _, subject = actor.partition("|")  # an issuer is a URL: the first "|" ends it
        member = ctx.module.member_id(Principal(issuer=issuer, subject=subject, app=""))
        if member is not None:
            members[actor] = member
    names = ctx.module.member_names(members.values())
    return {actor: names[m] for actor, m in members.items() if m in names}


@module.query(contract.settings_levels, permission=AUTHENTICATED, projections=(VALUES_PROJECTION,))
def levels_query(ctx: QueryCtx, params: LevelsParams) -> list[LevelRow]:
    """The raw values of each level, from the org root to the entity (for editors)."""
    key = _key(ctx, params.key)
    _require(ctx, key.read or PERM_READ, params.entity_id)
    chain = _chain(ctx.conn, params.entity_id)
    raw = _raw(ctx, chain, params.key)
    labels = _labels(ctx, chain)
    names = _actor_names(
        ctx, [r.changed_by for lvl, r in raw.items() if r.changed_by and (lvl == ORG_ROOT or lvl in labels)]
    )
    out: list[LevelRow] = []
    for lvl in chain:
        readable = lvl == ORG_ROOT or lvl in labels
        r = raw.get(lvl)
        changed_at: datetime | None = r.changed_at if r is not None else None
        out.append(
            LevelRow(
                level=lvl if readable else None,
                label=level_name(lvl, labels),
                values=dict(r.data) if r is not None else {},
                changed_by=r.changed_by if r is not None and readable else None,
                changed_at=changed_at,
                changed_by_name=names.get(r.changed_by or "") if r is not None and readable else None,
            )
        )
    return out


@module.query(contract.settings_overrides, permission=AUTHENTICATED, projections=(VALUES_PROJECTION,))
def overrides_query(ctx: QueryCtx, params: OverridesParams) -> list[OverrideRow]:
    """Every level the caller may read that sets fields of a key (V3-D74: the Settings app's tree
    marks): the org root first, then the entities by depth. Each entity level carries its
    ancestors, from the top level down."""
    from tgzr.orgs.org.levels import ancestors_of

    key = _key(ctx, params.key)
    permission = key.read or PERM_READ
    t = values_table
    rows = {r.level: r for r in ctx.conn.execute(select(t.c.level, t.c.data).where(t.c.key == params.key))}
    out: list[OverrideRow] = []
    root = rows.pop(ORG_ROOT, None)
    if root is not None and ctx.module.allows(ctx.principal, permission, ORG_ROOT):
        out.append(OverrideRow(level=ORG_ROOT, label=level_name(ORG_ROOT, {}), fields=sorted(root.data)))
    if not rows:
        return out
    e = entities_tree
    visible = ctx.conn.execute(
        select(e.c.id, e.c.code).where(e.c.id.in_(list(rows)), ctx.visible(e.c.id, permission))
    ).all()
    entity_rows = [
        OverrideRow(level=v.id, label=v.code, fields=sorted(rows[v.id].data), ancestors=ancestors_of(ctx.conn, v.id))
        for v in visible
    ]
    return out + sorted(entity_rows, key=lambda r: (len(r.ancestors), r.label))
