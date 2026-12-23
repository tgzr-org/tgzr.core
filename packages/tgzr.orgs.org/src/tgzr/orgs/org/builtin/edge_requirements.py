"""Built-in ``edge_requirements`` module: the home plugins a desktop needs (D48).

A desktop edge (the org client, ``tgzr.edge.nice_client``) asks with its identifier
(``tgzr.edge.nice_client==1.2.3``) and its platform (Python version and uv target).
Each installed module may declare ``Module(edge_requirements=fn)``; the org
calls every ``fn(EdgeInfo)``, merges the answers (one requirement per
package, markers evaluated for the caller's platform) and resolves them with
uv against its trusted indexes, for that platform.

The answer lists each plugin's merged requirement and its exact resolved
version. Nothing is refused at module change time: the callables can answer
differently on each call, so problems are reported when the query runs:

* ``errors``: a module's callable failed or returned something invalid; its
  plugins are left out, the others are still resolved.
* ``conflicts``: the set does not resolve (uv's message), with the packages
  it names and the modules that declared them; versions are then ``None``.

The answer also carries the **lock** (V3-D22): the merged plugins plus the
client itself (its exact version), resolved with
:func:`~tgzr.libs.package_management.compile_lock` into a requirements file
with hashes (``lock_text``) named by its ``lock_hash``; the agent builds the
org client's UI environment from it. Both are None on a conflict.

Results are cached per (edge, platform, groups, relations) for ``ttl`` seconds, and the
latest result of each is kept in memory for the admin UI.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from packaging.requirements import InvalidRequirement, Requirement
from pydantic import BaseModel, Field, field_validator, model_validator
from tgzr.libs.package_management import (
    Declared,
    LockFile,
    Merged,
    ResolutionError,
    Target,
    UvNotFound,
    compile_lock,
    merge,
)
from tgzr.orgs.org.auth import AUTHENTICATED
from tgzr.orgs.org.modules import EdgeInfo, Module, QueryCtx

if TYPE_CHECKING:
    from tgzr.orgs.org.modules.loader import ModuleRegistry
    from tgzr.orgs.org.settings import OrgSettings

log = logging.getLogger(__name__)

NAMESPACE = "edge_requirements"

module = Module(
    namespace=NAMESPACE,
    version="1.0.0",
    publisher="tgzr.orgs.org",
    description="Home plugins the org's modules need on desktops (built in)",
)


# -- models ---------------------------------------------------------------------


def parse_client(value: str) -> Requirement:
    """``<distribution>==<version>``, nothing else."""
    try:
        req = Requirement(value)
    except InvalidRequirement as e:
        raise ValueError(f"invalid edge identifier {value!r}: {e}") from None
    specs = list(req.specifier)
    if req.url or req.marker or req.extras or len(specs) != 1 or specs[0].operator != "==" or "*" in specs[0].version:
        raise ValueError(f"edge identifier must be '<distribution>==<version>', got {value!r}")
    return req


class EdgeQuery(BaseModel):
    client: str = Field(description="The edge's distribution and exact version, e.g. 'tgzr.edge.nice_client==1.2.3'")
    python_version: str = Field(description="The desktop's Python version, e.g. '3.12'")
    python_platform: str = Field(
        description="The desktop's uv target, e.g. 'x86_64-unknown-linux-gnu', 'aarch64-apple-darwin', "
        "'x86_64-pc-windows-msvc'"
    )

    @field_validator("client")
    @classmethod
    def _client(cls, v: str) -> str:
        return str(parse_client(v))

    def target(self) -> Target:
        return Target(self.python_version, self.python_platform)

    def edge_info(self, groups: frozenset[str] = frozenset(), relations: frozenset[str] = frozenset()) -> EdgeInfo:
        return EdgeInfo(parse_client(self.client), self.target(), frozenset(groups), frozenset(relations))

    @model_validator(mode="after")
    def _target(self) -> EdgeQuery:
        self.target()  # TargetError is a ValueError: a 422 for the caller
        return self


class EdgePlugin(BaseModel):
    name: str
    requirement: str = Field(description="The merged declarations: what an installed version must satisfy")
    version: str | None = Field(description="The exact version resolved for the caller's platform; None on conflict")
    declared_by: list[str]


class EdgeConflict(BaseModel):
    packages: list[str]
    modules: list[str]
    message: str


class EdgeModuleError(BaseModel):
    module: str
    message: str


class EdgeConnection(BaseModel):
    """App ``for_app`` of this org's client may get ``org``'s tokens from the desktop's
    token broker: declared by an established link whose target granted it."""

    org: str
    for_app: str


class EdgeRequirements(BaseModel):
    client: str
    python_version: str
    python_platform: str
    groups: list[str] = Field(default_factory=list[str])
    relations: list[str] = Field(default_factory=list[str], description="The caller's relations on org:self")
    indexes: list[str] = Field(description="Where to install the plugins from, in priority order")
    plugins: list[EdgePlugin]
    conflicts: list[EdgeConflict]
    errors: list[EdgeModuleError]
    resolved_at: float = Field(description="Unix time of the resolution (results are cached)")
    lock_hash: str | None = Field(default=None, description="sha256 of the UI lock; None on conflict")
    lock_text: str | None = Field(
        default=None, description="The UI lock: the plugins and the client, pinned with hashes; None on conflict"
    )
    connections: list[EdgeConnection] = Field(
        default_factory=list,
        description="Service connections (cross-org.md): this org's apps that may get another org's tokens",
    )


# -- resolution -----------------------------------------------------------------

Resolver = Callable[..., LockFile]


def _mentioned(name: str, message: str) -> bool:
    # uv prints names as declared or canonical; match any separator spelling.
    pattern = r"(?<![\w.-])" + r"[-_.]".join(map(re.escape, re.split(r"[-_.]+", name))) + r"(?![\w-])"
    return re.search(pattern, message, re.IGNORECASE) is not None


def _conflict(merged: Sequence[Merged], message: str) -> EdgeConflict:
    involved = [m for m in merged if _mentioned(m.name, message)] or list(merged)
    modules = list(dict.fromkeys(s for m in involved for s in m.sources))
    return EdgeConflict(packages=[m.name for m in involved], modules=modules, message=message)


def _declarations(ns: str, fn: Callable[[EdgeInfo], object], edge: EdgeInfo) -> list[Declared]:
    items = fn(edge)
    if isinstance(items, (str, Requirement)) or not hasattr(items, "__iter__"):
        raise TypeError(f"must return a list of requirements, got {type(items).__name__}")
    out = []
    for item in items:
        if isinstance(item, str):
            item = Requirement(item)
        elif not isinstance(item, Requirement):
            raise TypeError(f"requirements must be strings or packaging Requirements, got {type(item).__name__}")
        if item.url:
            raise ValueError(f"{item} is a URL requirement; home plugins come from the org's trusted indexes")
        out.append(Declared(ns, item))
    return out


class EdgeRequirementsService:
    def __init__(
        self,
        settings: OrgSettings,
        registry: ModuleRegistry,
        *,
        resolver: Resolver = compile_lock,
        ttl: float = 300.0,
        keep: int = 50,
    ):
        self.settings = settings
        self.registry = registry
        self.resolver = resolver
        self.ttl = ttl
        self.keep = keep
        self._cache: OrderedDict[tuple, tuple[float, EdgeRequirements]] = OrderedDict()
        self._lock = threading.Lock()

    @property
    def indexes(self) -> list[str]:
        return self.settings.trusted_indexes()

    def get(self, edge: EdgeInfo, *, refresh: bool = False) -> EdgeRequirements:
        key = (str(edge.client), edge.target, edge.groups, edge.relations)
        with self._lock:
            hit = self._cache.get(key)
            if hit and not refresh and time.monotonic() - hit[0] < self.ttl:
                return hit[1]
            result = self._compute(edge)
            self._cache[key] = (time.monotonic(), result)
            self._cache.move_to_end(key)
            while len(self._cache) > self.keep:
                self._cache.popitem(last=False)
            return result

    def recent(self) -> list[EdgeRequirements]:
        """The latest result of each (edge, platform, groups, relations) asked since the
        org started, newest first; at most ``keep``."""
        with self._lock:
            return [r for _, r in reversed(self._cache.values())]

    def _compute(self, edge: EdgeInfo) -> EdgeRequirements:
        declared: list[Declared] = []
        errors: list[EdgeModuleError] = []
        for ns, lm in self.registry.modules.items():
            fn = lm.module.edge_requirements
            if fn is None:
                continue
            try:
                declared += _declarations(ns, fn, edge)
            except Exception as e:  # one module's bug must not hide the others' plugins
                log.warning("edge_requirements of %s failed for %s: %s", ns, edge.client, e, exc_info=True)
                errors.append(EdgeModuleError(module=ns, message=f"{type(e).__name__}: {e}"))
        merged = merge(declared, edge.target)
        conflicts: list[EdgeConflict] = []
        pins: dict[str, str] = {}
        lock: LockFile | None = None
        # Always resolved, plugins or not: the lock holds the client itself, and the agent
        # builds the org client's UI environment from it (an org with no home plugin too).
        try:
            lock = self.resolver([edge.client, *(m.requirement for m in merged)], edge.target, indexes=self.indexes)
            pins = lock.pins
        except ResolutionError as e:
            conflicts.append(_conflict(merged, str(e)))
        except UvNotFound as e:
            errors.append(EdgeModuleError(module=NAMESPACE, message=str(e)))
        return EdgeRequirements(
            client=str(edge.client),
            python_version=edge.target.python_version,
            python_platform=edge.target.python_platform,
            groups=sorted(edge.groups),
            relations=sorted(edge.relations),
            indexes=self.indexes,
            plugins=[
                EdgePlugin(name=m.name, requirement=str(m.requirement), version=pins.get(m.name), declared_by=m.sources)
                for m in merged
            ],
            conflicts=conflicts,
            errors=errors,
            resolved_at=time.time(),
            lock_hash=lock.lock_hash if lock else None,
            lock_text=lock.text if lock else None,
        )


# -- query ----------------------------------------------------------------------


@module.query(NAMESPACE, permission=AUTHENTICATED)
def edge_requirements(ctx: QueryCtx, params: EdgeQuery) -> EdgeRequirements:
    """Home plugins this org's modules need on the calling desktop: each
    plugin's merged requirement and its exact version for the caller's
    platform, with any conflicts and module errors (D48). Open to any valid
    token; the modules may answer differently per group or org relation."""
    org = ctx.module.org
    who = org.access_summary(ctx.principal)
    answer = org.edge_requirements.get(params.edge_info(frozenset(who["groups"]), frozenset(who["relations"])))
    connections = [
        EdgeConnection(org=link.peer_url, for_app=c.for_app)
        for link in org.link_book.all()
        if link.direction == "outgoing" and link.state == "established"
        for c in link.grants.connections
    ]
    return answer.model_copy(update={"connections": connections}) if connections else answer
