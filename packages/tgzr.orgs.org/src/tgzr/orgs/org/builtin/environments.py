"""Built-in ``environments`` module: inherited Python requirements and locks
(V3-D18, V3-D19; requirements-and-environments.md).

- ``environments.Spec`` (one stream per ``(entity, profile)``; the org root is
  ``entity_id=None``, access object ``org:self``): ``Changed`` / ``Cleared``.
  Writing needs ``environments:write`` on the entity (bound to ``manager``,
  and ``admin`` on the org); reading ``environments:read`` (``viewer``,
  ``member`` on the org).
- **The fold** (:func:`fold`): module contributions
  (``Module(environment_requirements=fn)``), the org root spec, each
  ancestor's spec from the top, the entity's own spec. ``add`` intersects
  specifiers and unites extras, ``override`` replaces, ``constrain`` narrows
  without adding (a constraint on an absent package is passed to uv as a
  constraint), ``remove`` drops. ``interpreter`` and ``indexes``: the closest
  level wins; ``env``: keys merge, the closest wins, ``None`` unsets.
- **Spec hash**: sha256 of the normalized effective spec, target included
  (:func:`spec_hash`).
- ``environments.Lock`` streams (one per ``(spec_hash, target)``):
  ``Resolved`` (with the lock text, content-addressed by ``lock_hash``),
  ``Failed`` (uv's message) and ``Refreshed`` (its own stream per refresh).
- Projection ``environments.store``: tables ``environments_specs`` (own specs),
  ``environments_locks`` (immutable lock texts), ``environments_spec_locks``
  (the lock serving a spec hash on a target), ``environments_refreshes`` and
  ``environments_asks`` (the targets agents asked for).
- **Resolution**: on demand in ``environments.context`` (synchronous, through
  the command bus with a system principal), and ahead of time by the
  ``resolve_ahead`` reaction (``Spec.Changed``, ``entities.Entity.Moved``,
  ``Lock.Refreshed``) for the known targets: ``env_targets`` plus the targets
  asked for in the last ``env_recent_target_days``. Locks are sticky: a spec
  hash keeps its lock until a refresh covering the entity is newer.

Effective specs depend on the target (markers, module callables), so they are
computed when asked, not stored (``environments_specs`` holds own specs only).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from sqlalchemy import JSON, Column, Float, MetaData, String, Table, Text, delete, func, insert, select, update
from tgzr.libs.package_management import LockFile, ResolutionError, Target, TargetError, UvNotFound, compile_lock
from tgzr.orgs.contract.builtins import environments as contract
from tgzr.orgs.contract.builtins.environments import (
    ClearSpec,
    ContextParams,
    EnvContextResult,
    EnvSpec,
    ExplainEntry,
    ExplainStep,
    RecordLockFailed,
    RecordLockResolved,
    RefreshLocks,
    SetSpec,
    SpecRow,
    SpecsParams,
    TargetModel,
)
from tgzr.orgs.eventstore import AggregateNotFound, ConcurrencyError, EventFilter, StoredEvent
from tgzr.orgs.org.builtin.entities import ancestors as entities_ancestors
from tgzr.orgs.org.builtin.entities import entity_object
from tgzr.orgs.org.builtin.entities import tree as entities_tree
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    EnvContext,
    Module,
    OrgAggregate,
    Projection,
    QueryCtx,
    ReactionCtx,
    event,
)

if TYPE_CHECKING:
    from tgzr.orgs.org.modules.loader import ModuleRegistry
    from tgzr.orgs.org.settings import OrgSettings

log = logging.getLogger(__name__)

NAMESPACE = "environments"
PERM_READ = "environments:read"
PERM_WRITE = "environments:write"
PERM_RESOLVE = "environments:resolve"  # the org itself (system principal); org admins
ORG_ROOT = "org:self"  # the org root's key in the tables

module = Module(
    namespace=NAMESPACE,
    version="1.0.0",
    publisher="tgzr.orgs.org",
    description="Inherited Python requirements on entities, resolved into locks (built in)",
    permissions={
        PERM_WRITE: {"entity": "manager", "org": "admin"},
        PERM_READ: {"entity": "viewer", "org": "member"},
    },
)

_NS = uuid.UUID("5f0c3e0e-8f43-4a8e-9d55-2f6f8a5d1c37")


def spec_stream_id(entity_id: str | None, profile: str) -> str:
    return str(uuid.uuid5(_NS, f"spec|{entity_id or ORG_ROOT}|{profile}"))


def lock_stream_id(spec_hash: str, target: str) -> str:
    return str(uuid.uuid5(_NS, f"lock|{spec_hash}|{target}"))


def target_key(target: Target) -> str:
    return f"{target.python_version} {target.python_platform}"


def parse_target_key(key: str) -> Target:
    version, platform = key.split(" ", 1)
    return Target(version, platform)


def _object(entity_id: str | None) -> str:
    return entity_object(entity_id) if entity_id else ORG_ROOT


def _entity_on(ctx: Any, payload: Any, aggregate_id: str | None) -> str:
    """Checked on the entity the payload names (``org:self`` for the org root); never loads."""
    return _object(payload.entity_id)


# -- aggregates ---------------------------------------------------------------------


class Spec(OrgAggregate):
    TOPIC = "environments.Spec"

    Changed = contract.SpecChanged
    Cleared = contract.SpecCleared

    entity_id: str | None = None
    profile: str = ""
    spec: dict[str, Any] | None = None

    def access_object(self) -> str:
        return _object(self.entity_id)

    @event(Changed)
    def _change(self, entity_id: str | None, profile: str, spec: dict[str, Any]) -> None:
        self.entity_id, self.profile, self.spec = entity_id, profile, dict(spec)

    @event(Cleared)
    def _clear(self, entity_id: str | None, profile: str) -> None:
        self.entity_id, self.profile, self.spec = entity_id, profile, None


class Lock(OrgAggregate):
    """One stream per (spec hash, target); a refresh has a stream of its own."""

    TOPIC = "environments.Lock"

    Resolved = contract.LockResolved
    Failed = contract.LockFailed
    Refreshed = contract.LockRefreshed

    lock_hash: str | None = None

    @event(Resolved)
    def _resolved(
        self,
        spec_hash: str,
        target: str,
        lock_hash: str,
        text: str,
        profile: str | None,
        dcc_version: str | None,
        provided: dict[str, str],
    ) -> None:
        self.lock_hash = lock_hash

    @event(Failed)
    def _failed(
        self,
        spec_hash: str,
        target: str,
        error: str,
        profile: str | None,
        dcc_version: str | None,
        provided: dict[str, str],
    ) -> None:
        pass

    @event(Refreshed)
    def _refreshed(self, scope: dict[str, Any], by: str) -> None:
        pass


module.aggregate(Spec, read_permission=PERM_READ)
module.aggregate(Lock, read_permission=PERM_READ)

# -- projection ---------------------------------------------------------------------

metadata = MetaData()
specs_table = Table(
    "environments_specs",
    metadata,
    Column("entity_key", String(36), primary_key=True),  # entity id, or "org:self"
    Column("profile", String(50), primary_key=True),
    Column("spec", JSON, nullable=False),
    Column("updated_at", Float, nullable=False),
)
locks_table = Table(
    "environments_locks",
    metadata,
    Column("lock_hash", String(64), primary_key=True),
    Column("target", String(100), nullable=False),
    Column("text", Text, nullable=False),
    Column("created_at", Float, nullable=False),
)
spec_locks_table = Table(
    "environments_spec_locks",
    metadata,
    Column("spec_hash", String(64), primary_key=True),
    Column("target", String(100), primary_key=True),
    Column("lock_hash", String(64), nullable=True),  # None: the last resolution failed
    Column("error", Text, nullable=True),
    Column("resolved_at", Float, nullable=False),
)
refreshes_table = Table(
    "environments_refreshes",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("entity_key", String(36), nullable=False, index=True),
    Column("profile", String(50), nullable=False),
    Column("at", Float, nullable=False),
    Column("by", String(300), nullable=False),
)
asks_table = Table(
    "environments_asks",
    metadata,
    Column("key", String(64), primary_key=True),  # sha256 of the fields below
    Column("profile", String(50), nullable=False),
    Column("target", String(100), nullable=False),
    Column("dcc_version", String(50), nullable=True),
    Column("provided", JSON, nullable=False),
    Column("last_asked", Float, nullable=False),
)

STORE_PROJECTION = "environments.store"


def _ask_key(profile: str, target: str, dcc_version: str | None, provided: dict[str, str]) -> str:
    raw = json.dumps([profile, target, dcc_version, sorted(provided.items())], separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


class StoreProjection(Projection):
    name = STORE_PROJECTION
    metadata = metadata
    event_types = frozenset(
        {
            "environments.Spec.Changed",
            "environments.Spec.Cleared",
            "environments.Lock.Resolved",
            "environments.Lock.Failed",
            "environments.Lock.Refreshed",
        }
    )

    def handle(self, conn, ev) -> None:
        d = ev.data
        at = ev.occurred_at.timestamp()
        match ev.event_type:
            case "environments.Spec.Changed" | "environments.Spec.Cleared":
                key = d.get("entity_id") or ORG_ROOT
                t = specs_table
                conn.execute(delete(t).where(t.c.entity_key == key, t.c.profile == d["profile"]))
                if ev.event_type.endswith("Changed"):
                    conn.execute(insert(t).values(entity_key=key, profile=d["profile"], spec=d["spec"], updated_at=at))
            case "environments.Lock.Resolved" | "environments.Lock.Failed":
                ok = ev.event_type.endswith("Resolved")
                if (
                    ok
                    and conn.execute(
                        select(locks_table.c.lock_hash).where(locks_table.c.lock_hash == d["lock_hash"])
                    ).first()
                    is None
                ):
                    conn.execute(
                        insert(locks_table).values(
                            lock_hash=d["lock_hash"], target=d["target"], text=d["text"], created_at=at
                        )
                    )
                t = spec_locks_table
                row = (t.c.spec_hash == d["spec_hash"]) & (t.c.target == d["target"])
                values = {
                    "lock_hash": d["lock_hash"] if ok else None,
                    "error": None if ok else d["error"],
                    "resolved_at": at,
                }
                if not ok and conn.execute(select(t.c.lock_hash).where(row)).scalar() is not None:
                    # A failed refresh keeps the lock that worked (sticky); the error is kept beside it.
                    values = {"error": d["error"], "resolved_at": at}
                if conn.execute(update(t).where(row).values(**values)).rowcount == 0:
                    conn.execute(insert(t).values(spec_hash=d["spec_hash"], target=d["target"], **values))
                if d.get("profile"):
                    provided = dict(d.get("provided") or {})
                    key = _ask_key(d["profile"], d["target"], d.get("dcc_version"), provided)
                    a = asks_table
                    if conn.execute(update(a).where(a.c.key == key).values(last_asked=at)).rowcount == 0:
                        conn.execute(
                            insert(a).values(
                                key=key,
                                profile=d["profile"],
                                target=d["target"],
                                dcc_version=d.get("dcc_version"),
                                provided=provided,
                                last_asked=at,
                            )
                        )
            case "environments.Lock.Refreshed":
                scope = d.get("scope") or {}
                conn.execute(
                    insert(refreshes_table).values(
                        id=ev.event_id,
                        entity_key=scope.get("entity_id") or ORG_ROOT,
                        profile=scope.get("profile", ""),
                        at=at,
                        by=d.get("by", ""),
                    )
                )


module.projection(StoreProjection())

# -- the fold -------------------------------------------------------------------------


@dataclass(frozen=True)
class Level:
    """One level of the fold: ``key`` is ``module:<ns>``, ``org`` or ``entity:<id>``."""

    key: str
    label: str
    spec: EnvSpec


@dataclass
class _Req:
    name: str
    specifier: SpecifierSet
    extras: set[str]

    def __str__(self) -> str:
        extras = f"[{','.join(sorted(self.extras))}]" if self.extras else ""
        return f"{self.name}{extras}{self.specifier}"


@dataclass
class Effective:
    """The effective spec of an (entity, profile) for a target."""

    target: Target
    requirements: dict[str, _Req] = field(default_factory=dict[str, _Req])
    constraints: dict[str, SpecifierSet] = field(default_factory=dict[str, SpecifierSet])
    interpreter: str | None = None
    env: dict[str, str | None] = field(default_factory=dict[str, str | None])
    indexes: list[str] = field(default_factory=list[str])
    provided: dict[str, str] = field(default_factory=dict[str, str])
    explain: dict[str, list[ExplainStep]] = field(default_factory=dict[str, list[ExplainStep]])

    def requirement_list(self) -> list[str]:
        return [str(self.requirements[n]) for n in sorted(self.requirements)]

    def constraint_list(self) -> list[str]:
        """Constraints for uv: on packages not required directly (the others are folded in)."""
        return [f"{n}{s}" for n, s in sorted(self.constraints.items()) if str(s) and n not in self.requirements]

    def normalized(self) -> dict[str, Any]:
        """The spec hash's input: packages sorted by name, specifiers canonical,
        env sorted, target added."""
        return {
            "requirements": self.requirement_list(),
            "constraints": self.constraint_list(),
            "interpreter": self.interpreter,
            "env": sorted(self.env.items(), key=lambda kv: kv[0]),
            "indexes": list(self.indexes),
            "provided": sorted(self.provided.items()),
            "target": [self.target.python_version, self.target.python_platform],
        }

    @property
    def spec_hash(self) -> str:
        raw = json.dumps(self.normalized(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode()).hexdigest()

    def explain_entries(self) -> list[ExplainEntry]:
        out = []
        for name in sorted(self.explain):
            req = self.requirements.get(name)
            cons = self.constraints.get(name)
            out.append(
                ExplainEntry(
                    package=name,
                    requirement=str(req) if req else None,
                    constraint=f"{name}{cons}" if cons is not None and str(cons) and req is None else None,
                    steps=self.explain[name],
                )
            )
        return out


_PY_INTERPRETER = re.compile(r"^3\.\d{1,2}(\.\d{1,3})?$")


def effective_target(profile: str, interpreter: str | None, target: Target) -> Target:
    """For ``python`` and ``farm:`` profiles the spec's interpreter (``3.12``)
    is the Python resolved for; a DCC's interpreter is the caller's."""
    if interpreter and not profile.startswith("dcc:") and _PY_INTERPRETER.match(interpreter):
        return Target(interpreter, target.python_platform)
    return target


def fold(
    levels: Sequence[Level],
    target: Target,
    *,
    trusted_indexes: Sequence[str],
    provided: dict[str, str] | None = None,
) -> Effective:
    """Fold ``levels`` (most general first: modules, the org, ancestors, the
    entity) into the effective spec for ``target``. Requirements whose markers
    do not apply to the target are ignored (and explained)."""
    eff = Effective(target=target, indexes=list(trusted_indexes))
    eff.provided = {canonicalize_name(k): v for k, v in (provided or {}).items()}
    indexes: list[str] | None = None
    for level in levels:
        spec = level.spec
        if spec.interpreter is not None:
            eff.interpreter = spec.interpreter
        if spec.indexes is not None:
            indexes = list(spec.indexes)
        eff.env.update(spec.env)
        for op in spec.ops:
            _apply(eff, level, op.op, op.requirement)
    if indexes is not None:
        allowed = set(trusted_indexes)
        eff.indexes = [i for i in indexes if i in allowed]
    eff.env = dict(sorted(eff.env.items()))
    return eff


def _apply(eff: Effective, level: Level, op: str, text: str) -> None:
    def step(name: str, effect: str) -> None:
        eff.explain.setdefault(name, []).append(
            ExplainStep(level=level.key, label=level.label, op=op, requirement=text, effect=effect)
        )

    if op == "remove":
        name = canonicalize_name(text)
        step(name, "removed" if eff.requirements.pop(name, None) is not None else "ignored")
        return
    req = Requirement(text)
    name = canonicalize_name(req.name)
    if not eff.target.applies(req):
        step(name, "ignored")
        return
    current = eff.requirements.get(name)
    if op == "add":
        if current is None:
            spec = req.specifier & eff.constraints.get(name, SpecifierSet())
            eff.requirements[name] = _Req(name, spec, set(req.extras))
            step(name, "added")
        else:
            current.specifier &= req.specifier
            current.extras |= set(req.extras)
            step(name, "intersected")
    elif op == "override":
        eff.requirements[name] = _Req(name, req.specifier, set(req.extras))
        eff.constraints.pop(name, None)
        step(name, "replaced")
    elif op == "constrain":
        if current is not None:
            current.specifier &= req.specifier
            step(name, "constrained")
        eff.constraints[name] = eff.constraints.get(name, SpecifierSet()) & req.specifier
        if current is None:
            step(name, "constraint")


def module_levels(registry: ModuleRegistry, ctx: EnvContext) -> tuple[list[Level], dict[str, str]]:
    """One ``add`` level per module declaring ``environment_requirements``, and the
    modules whose callable failed (namespace -> message): their requirements are left out."""
    levels: list[Level] = []
    errors: dict[str, str] = {}
    for ns, lm in registry.modules.items():
        fn = lm.module.environment_requirements
        if fn is None:
            continue
        try:
            items = fn(ctx)
            if isinstance(items, (str, Requirement)) or not hasattr(items, "__iter__"):
                raise TypeError(f"must return a list of requirements, got {type(items).__name__}")
            ops = []
            for item in items:
                if not isinstance(item, (str, Requirement)):
                    raise TypeError(f"requirements must be strings or Requirements, got {type(item).__name__}")
                ops.append(contract.ReqOp(op="add", requirement=str(item)))
        except Exception as e:  # one module's bug must not hide the rest
            log.warning("environment_requirements of %s failed: %s", ns, e, exc_info=True)
            errors[ns] = f"{type(e).__name__}: {e}"
            continue
        if ops:
            levels.append(Level(f"module:{ns}", ns, EnvSpec(ops=ops)))
    return levels, errors


# -- the service on the Org -------------------------------------------------------------

Resolver = Callable[..., LockFile]


@dataclass
class Resolution:
    spec_hash: str
    target: str
    lock_hash: str | None
    error: str | None
    resolved_at: float | None


@dataclass
class ContextAnswer:
    effective: Effective
    spec_hash: str
    module_errors: dict[str, str]
    path: list[str]


class EnvironmentsService:
    """Folds specs and resolves locks for the org (``org.environments``).
    ``resolver`` is :func:`compile_lock` unless replaced (tests)."""

    def __init__(self, org: Any, settings: OrgSettings, registry: ModuleRegistry, *, resolver: Resolver = compile_lock):
        self.org = org
        self.settings = settings
        self.registry = registry
        self.resolver = resolver
        self._texts: dict[str, str] = {}  # lock hash -> text, until the projection has it
        self._guard = threading.Lock()
        self._key_locks: dict[tuple[str, str], threading.Lock] = {}

    @property
    def trusted_indexes(self) -> list[str]:
        return list(dict.fromkeys(self.settings.trusted_publishers.values()))

    # -- reading --------------------------------------------------------

    def lock_text(self, lock_hash: str) -> str | None:
        with self.org.read_engine.connect() as conn:
            text = conn.execute(select(locks_table.c.text).where(locks_table.c.lock_hash == lock_hash)).scalar()
        return text if text is not None else self._texts.get(lock_hash)

    def path_of(self, conn: Any, entity_id: str | None) -> tuple[list[str], str | None]:
        """The entity's ancestors root first, then the entity; and its type."""
        if entity_id is None:
            return [], None
        etype = conn.execute(select(entities_tree.c.type).where(entities_tree.c.id == entity_id)).scalar()
        if etype is None:
            raise AggregateNotFound(f"no entity {entity_id}")
        a = entities_ancestors
        ids = conn.execute(
            select(a.c.ancestor_id).where(a.c.descendant_id == entity_id).order_by(a.c.depth.desc())
        ).scalars()
        return list(ids), etype

    def levels(self, conn: Any, path: list[str], profile: str) -> list[Level]:
        keys = [ORG_ROOT, *path]
        rows = {
            r.entity_key: r.spec
            for r in conn.execute(
                select(specs_table.c.entity_key, specs_table.c.spec).where(
                    specs_table.c.entity_key.in_(keys), specs_table.c.profile == profile
                )
            )
        }
        labels: dict[str, str] = {}
        if path:
            for r in conn.execute(
                select(entities_tree.c.id, entities_tree.c.type, entities_tree.c.code).where(
                    entities_tree.c.id.in_(path)
                )
            ):
                labels[r.id] = f"{r.type} {r.code}"
        out = []
        for key in keys:
            if key in rows:
                is_org = key == ORG_ROOT
                out.append(
                    Level(
                        "org" if is_org else f"entity:{key}",
                        "org" if is_org else labels.get(key, key),
                        EnvSpec.model_validate(rows[key]),
                    )
                )
        return out

    def context(
        self,
        conn: Any,
        entity_id: str | None,
        profile: str,
        target: Target,
        *,
        dcc_version: str | None = None,
        provided: dict[str, str] | None = None,
    ) -> ContextAnswer:
        path, etype = self.path_of(conn, entity_id)
        own = self.levels(conn, path, profile)
        interpreter = next((lv.spec.interpreter for lv in reversed(own) if lv.spec.interpreter), None)
        target = effective_target(profile, interpreter, target)
        ectx = EnvContext(
            profile=profile,
            target=target,
            dcc_name=profile.split(":", 1)[1] if profile.startswith("dcc:") else None,
            dcc_version=dcc_version,
            entity_id=entity_id,
            entity_type=etype,
            entity_path=tuple(path),
        )
        mods, errors = module_levels(self.registry, ectx)
        eff = fold([*mods, *own], target, trusted_indexes=self.trusted_indexes, provided=provided)
        return ContextAnswer(eff, eff.spec_hash, errors, path)

    def current(self, conn: Any, answer: ContextAnswer, profile: str) -> Resolution | None:
        """The lock serving the answer's spec hash, unless a refresh covering the
        entity is newer, or it failed more than ``env_failed_retry_seconds`` ago."""
        tkey = target_key(answer.effective.target)
        t = spec_locks_table
        row = conn.execute(select(t).where(t.c.spec_hash == answer.spec_hash, t.c.target == tkey)).first()
        if row is None:
            return None
        r = refreshes_table
        refreshed = conn.execute(
            select(func.max(r.c.at)).where(r.c.entity_key.in_([ORG_ROOT, *answer.path]), r.c.profile == profile)
        ).scalar()
        if refreshed is not None and refreshed > row.resolved_at:
            return None
        if row.lock_hash is None and time.time() - row.resolved_at > self.settings.env_failed_retry_seconds:
            return None
        return Resolution(answer.spec_hash, tkey, row.lock_hash, row.error, row.resolved_at)

    # -- resolving ----------------------------------------------------------

    def compute(self, eff: Effective, spec_hash: str) -> tuple[LockFile | None, str | None]:
        """Run the resolver; returns (lock, None) or (None, uv's message)."""
        try:
            lock = self.resolver(
                eff.requirement_list(),
                eff.target,
                indexes=eff.indexes,
                constraints=eff.constraint_list(),
                provided=eff.provided,
                spec_hash=spec_hash,
                timeout=self.settings.env_resolve_timeout,
            )
        except (ResolutionError, UvNotFound, ValueError) as e:
            return None, str(e)
        with self._guard:
            self._texts[lock.lock_hash] = lock.text
        return lock, None

    def record_payload(
        self,
        eff: Effective,
        spec_hash: str,
        lock: LockFile | None,
        error: str | None,
        asked: tuple[str, str | None] | None,
    ) -> tuple[str, RecordLockResolved | RecordLockFailed]:
        extra: dict[str, Any] = {}
        if asked is not None:
            extra = {"profile": asked[0], "dcc_version": asked[1], "provided": dict(eff.provided)}
        tkey = target_key(eff.target)
        if lock is not None:
            return "record_resolved", RecordLockResolved(
                spec_hash=spec_hash, target=tkey, lock_hash=lock.lock_hash, text=lock.text, **extra
            )
        return "record_failed", RecordLockFailed(spec_hash=spec_hash, target=tkey, error=error or "", **extra)

    def resolve_now(self, eff: Effective, spec_hash: str, *, profile: str, dcc_version: str | None) -> Resolution:
        """Resolve on demand and record the outcome through the command bus. One
        resolution per (spec hash, target) at a time in this process."""
        from tgzr.orgs.org.auth import system_principal

        tkey = target_key(eff.target)
        with self._guard:
            key_lock = self._key_locks.setdefault((spec_hash, tkey), threading.Lock())
        with key_lock:
            lock, error = self.compute(eff, spec_hash)
            command, payload = self.record_payload(eff, spec_hash, lock, error, (profile, dcc_version))
            who = system_principal("environments", (f"{NAMESPACE}:*",))
            for attempt in range(5):
                try:
                    self.org.commands.execute(who, Lock.TOPIC, command, payload)
                    break
                except ConcurrencyError:
                    # The resolve_ahead reaction recorded this lock stream at the same time:
                    # the command reloads the stream, so running it again appends after it.
                    if attempt == 4:
                        raise
        return Resolution(spec_hash, tkey, lock.lock_hash if lock else None, error, time.time())

    def known_targets(self, conn: Any, profile: str) -> list[tuple[Target, str | None, dict[str, str]]]:
        """``env_targets`` (python and farm profiles), plus what agents asked for
        this profile in the last ``env_recent_target_days``."""
        out: dict[str, tuple[Target, str | None, dict[str, str]]] = {}
        if not profile.startswith("dcc:"):
            for t in self.settings.env_targets:
                try:
                    target = Target(t["python_version"], t["python_platform"])
                except (KeyError, TargetError) as e:
                    log.warning("ignoring env_targets entry %r: %s", t, e)
                    continue
                out[_ask_key(profile, target_key(target), None, {})] = (target, None, {})
        since = time.time() - self.settings.env_recent_target_days * 86400
        a = asks_table
        for r in conn.execute(select(a).where(a.c.profile == profile, a.c.last_asked >= since)):
            try:
                out.setdefault(r.key, (parse_target_key(r.target), r.dcc_version, dict(r.provided or {})))
            except (ValueError, TargetError):
                continue
        return list(out.values())


def _org(ctx: Any) -> Any:
    return ctx.module.org


# -- commands -------------------------------------------------------------------------------


def _check_entity(ctx: CommandCtx, entity_id: str | None) -> None:
    if entity_id is None:
        return
    created = ctx.module.read_events(
        after=0,
        limit=1,
        filter=EventFilter.of(event_types=["entities.Entity.Created"], stream_ids=[entity_id]),
    )
    if not created:
        raise CommandRejected(f"unknown entity {entity_id}")


def _load_or_blank(ctx: CommandCtx, cls: type[Any], stream_id: str) -> Any:
    try:
        return ctx.load(cls, stream_id)
    except AggregateNotFound:
        return cls.blank(stream_id)


@module.command(contract.set_spec, aggregate=Spec, permission=PERM_WRITE, on=_entity_on)
def set_spec(ctx: CommandCtx, payload: SetSpec) -> Spec:
    """Set the environment spec of an entity (or the org root) for a profile."""
    _check_entity(ctx, payload.entity_id)
    if payload.spec.indexes is not None:
        trusted = set(_org(ctx).environments.trusted_indexes)
        unknown = [i for i in payload.spec.indexes if i not in trusted]
        if unknown:
            raise CommandRejected(f"not a trusted index of this org: {', '.join(unknown)}")
    spec = _load_or_blank(ctx, Spec, spec_stream_id(payload.entity_id, payload.profile))
    data = payload.spec.model_dump(mode="json")
    if spec.spec != data:
        spec._change(entity_id=payload.entity_id, profile=payload.profile, spec=data)
    return spec


@module.command(contract.clear_spec, aggregate=Spec, permission=PERM_WRITE, on=_entity_on)
def clear_spec(ctx: CommandCtx, payload: ClearSpec) -> Spec:
    """Remove an entity's (or the org root's) spec for a profile; it inherits again."""
    spec = _load_or_blank(ctx, Spec, spec_stream_id(payload.entity_id, payload.profile))
    if spec.spec is None:
        raise CommandRejected(f"no {payload.profile} spec on {_object(payload.entity_id)}")
    spec._clear(entity_id=payload.entity_id, profile=payload.profile)
    return spec


@module.command(contract.refresh, aggregate=Lock, permission=PERM_WRITE, on=_entity_on)
def refresh(ctx: CommandCtx, payload: RefreshLocks) -> Lock:
    """Resolve the locks of a subtree and profile again: picks up new versions."""
    _check_entity(ctx, payload.entity_id)
    lock = Lock.blank(str(uuid.uuid4()))
    lock._refreshed(scope={"entity_id": payload.entity_id, "profile": payload.profile}, by=ctx.actor)
    return lock


@module.command(contract.record_resolved, aggregate=Lock, permission=PERM_RESOLVE)
def record_resolved(ctx: CommandCtx, payload: RecordLockResolved) -> Lock:
    """Record which lock serves a spec hash on a target (the org's resolver)."""
    lock = _load_or_blank(ctx, Lock, lock_stream_id(payload.spec_hash, payload.target))
    lock._resolved(**payload.model_dump())
    return lock


@module.command(contract.record_failed, aggregate=Lock, permission=PERM_RESOLVE)
def record_failed(ctx: CommandCtx, payload: RecordLockFailed) -> Lock:
    """Record that a spec hash does not resolve on a target, with uv's message."""
    lock = _load_or_blank(ctx, Lock, lock_stream_id(payload.spec_hash, payload.target))
    lock._failed(**payload.model_dump())
    return lock


# -- queries ----------------------------------------------------------------------------------


def _target(t: TargetModel) -> Target:
    try:
        return Target(t.python_version, t.python_platform)
    except TargetError as e:
        raise CommandRejected(str(e)) from None


def _farm_dcc(ctx: QueryCtx, params: ContextParams) -> tuple[TargetModel, dict[str, str]]:
    """The target and bundled packages of ``params``' DCC version, as the enrolled hosts
    reported it (V3-D57); ``params.target``'s platform, when given, chooses among them."""
    from tgzr.orgs.org.builtin.hosts import HOST_DCCS_PROJECTION, farm_dcc, fresh, org_host_dccs

    name, version = params.profile.removeprefix("dcc:"), str(params.dcc_version)
    fresh(_org(ctx), HOST_DCCS_PROJECTION)
    row = farm_dcc(ctx.conn, name, version, params.target.python_platform if params.target else None)
    if row is None:
        known = sorted(
            {
                f"{r.version} ({r.python_platform})"
                for r in ctx.conn.execute(select(org_host_dccs).where(org_host_dccs.c.name == name))
            }
        )
        where = f" on {params.target.python_platform}" if params.target else ""
        raise CommandRejected(
            f"no enrolled host reported {name} {version}{where}: "
            + (f"the farm has {', '.join(known)}" if known else f"no host reported {name} (tgzr host report-dccs)")
        )
    return TargetModel(python_version=row.python_version, python_platform=row.python_platform), row.provided


@module.query(contract.context, permission=PERM_READ, on=_entity_on)
def context_query(ctx: QueryCtx, params: ContextParams) -> EnvContextResult:
    """The environment of an entity's context for a profile and target: the
    effective spec, its spec hash and lock (resolved now if missing, up to
    ``env_resolve_timeout``), and ``explain``: who added, overrode or removed
    each package."""
    svc: EnvironmentsService = _org(ctx).environments
    target, provided = params.target, params.provided
    if params.farm:
        target, provided = _farm_dcc(ctx, params)
    assert target is not None  # ContextParams: a target, or farm
    answer = svc.context(
        ctx.conn,
        params.entity_id,
        params.profile,
        _target(target),
        dcc_version=params.dcc_version,
        provided=provided,
    )
    eff = answer.effective
    res = svc.current(ctx.conn, answer, params.profile)
    if res is None and params.resolve:
        res = svc.resolve_now(eff, answer.spec_hash, profile=params.profile, dcc_version=params.dcc_version)
    lock_hash = res.lock_hash if res else None
    return EnvContextResult(
        entity_id=params.entity_id,
        profile=params.profile,
        target=TargetModel(python_version=eff.target.python_version, python_platform=eff.target.python_platform),
        spec_hash=answer.spec_hash,
        lock_hash=lock_hash,
        lock_url=f"/locks/{lock_hash}" if lock_hash else None,
        error=res.error if res else None,
        resolved_at=res.resolved_at if res else None,
        interpreter=eff.interpreter,
        env={k: v for k, v in eff.env.items() if v is not None},
        unset=[k for k, v in eff.env.items() if v is None],
        indexes=eff.indexes,
        requirements=eff.requirement_list(),
        constraints=eff.constraint_list(),
        explain=eff.explain_entries(),
        module_errors=answer.module_errors,
    )


@module.query(contract.specs, permission=PERM_READ, on=_entity_on)
def specs_query(ctx: QueryCtx, params: SpecsParams) -> list[SpecRow]:
    """The specs set on one entity (or the org root), one per profile."""
    t = specs_table
    stmt = select(t).where(t.c.entity_key == (params.entity_id or ORG_ROOT))
    if params.profile:
        stmt = stmt.where(t.c.profile == params.profile)
    return [
        SpecRow(entity_id=params.entity_id, profile=r.profile, spec=EnvSpec.model_validate(r.spec))
        for r in ctx.conn.execute(stmt.order_by(t.c.profile))
    ]


# -- resolving ahead of time -------------------------------------------------------------------


def _catch_up(org: Any, names: Iterable[str], position: int) -> None:
    """Wait until the projections read here have seen the event. Without running
    followers (tests, CLI) the scheduler's pass already ran the projections,
    which come before the reactions."""
    if not org.followers.running:
        return
    for name in names:
        if not org.projections.get(name).wait_for(position, 10.0):
            log.warning("%s has not reached position %s; resolving from what it has", name, position)


def _profiles_under(conn: Any, keys: list[str]) -> set[str]:
    rows = conn.execute(select(specs_table.c.profile).where(specs_table.c.entity_key.in_(keys)).distinct())
    return set(rows.scalars())


@module.reaction(
    "environments.Spec.Changed", "entities.Entity.Moved", "environments.Lock.Refreshed", name="resolve_ahead"
)
def resolve_ahead(ctx: ReactionCtx, ev: StoredEvent) -> None:
    """Resolve the new spec hashes of the affected entities for the known
    targets (a refresh resolves them again even if they have a lock)."""
    org = _org(ctx)
    svc: EnvironmentsService = org.environments
    _catch_up(org, ["entities.tree", STORE_PROJECTION], ev.position)
    force = ev.event_type == "environments.Lock.Refreshed"
    if ev.event_type == "entities.Entity.Moved":
        root: str | None = ev.stream_id
    elif force:
        root = (ev.data.get("scope") or {}).get("entity_id")
    else:
        root = ev.data.get("entity_id")
    with org.read_engine.connect() as conn:
        a = entities_ancestors
        if root is None:
            subtree: list[str | None] = [None, *conn.execute(select(entities_tree.c.id)).scalars()]
        else:
            subtree = list(conn.execute(select(a.c.descendant_id).where(a.c.ancestor_id == root)).scalars())
        if ev.event_type == "entities.Entity.Moved":
            path, _ = svc.path_of(conn, root)
            below = [s for s in subtree if s]
            profiles = _profiles_under(conn, [ORG_ROOT, *path, *below])
        elif force:
            profiles = {(ev.data.get("scope") or {}).get("profile", "python")}
        else:
            profiles = {ev.data["profile"]}
        done: set[tuple[str, str]] = set()
        for profile in sorted(profiles):
            targets = svc.known_targets(conn, profile)
            for entity_id in subtree:
                for target, dcc_version, provided in targets:
                    try:
                        answer = svc.context(
                            conn, entity_id, profile, target, dcc_version=dcc_version, provided=provided
                        )
                    except AggregateNotFound:
                        continue
                    key = (answer.spec_hash, target_key(answer.effective.target))
                    if key in done:
                        continue
                    done.add(key)
                    if not force and svc.current(conn, answer, profile) is not None:
                        continue
                    lock, error = svc.compute(answer.effective, answer.spec_hash)
                    command, payload = svc.record_payload(answer.effective, answer.spec_hash, lock, error, None)
                    ctx.dispatch(Lock.TOPIC, command, payload)


__all__ = [
    "PERM_READ",
    "PERM_RESOLVE",
    "PERM_WRITE",
    "Effective",
    "EnvironmentsService",
    "Level",
    "Lock",
    "Spec",
    "effective_target",
    "fold",
    "lock_stream_id",
    "module",
    "spec_stream_id",
    "target_key",
]
