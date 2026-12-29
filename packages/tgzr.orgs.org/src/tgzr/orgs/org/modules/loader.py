"""Module discovery, trust checks and the registry (spec: Module system, Trust).

Load-time checks, in order. Any failure refuses the module and the org will
not start with it:

1. The entry point yields a :class:`Module`.
2. Its publisher is on the org's allowlist (``trusted_publishers``).
3. Provenance: the module's distribution is pinned in the org's ``uv.lock``
   and was resolved from that publisher's package index. Local path/editable
   sources are accepted only with ``allow_local_modules`` (development).
4. Its ``org_api`` range accepts this org's module API version.
5. Every namespace it ``requires`` is loaded; load order follows ``requires``.
6. Namespaces, aggregate types, event types, projections and permissions do
   not collide.
7. Each contribution goes to an extension point of the contributor itself or of a
   module it requires, and is an instance of the point's class (V3-D63).

Accepted risk (spec): modules run in-process and could bypass all of this by
importing internals. Trust in the publisher is the control.
"""

from __future__ import annotations

import logging
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass, field
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from typing import Any

from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from tgzr.orgs.org import MODULE_API_VERSION
from tgzr.orgs.org.auth import AUTHENTICATED
from tgzr.orgs.org.modules.api import (
    AggregateSpec,
    BackgroundSpec,
    CommandSpec,
    Module,
    PageSpec,
    QuerySpec,
    ReactionSpec,
)
from tgzr.orgs.org.projections import Projection
from tgzr.orgs.org.settings import OrgSettings

log = logging.getLogger(__name__)

ENTRY_POINT_GROUP = "tgzr.orgs.modules"
# Namespaces of the modules built into tgzr.orgs.org itself (D46). They are
# always loaded, skip the publisher and provenance checks, and no other module
# may claim them.
RESERVED_NAMESPACES = frozenset(
    {
        "org",
        "edge_requirements",
        "user_documents",
        "entities",
        "access",
        "links",
        "settings",
        "secrets",
        "terms",
        "avatar",
    }
)


class ModuleLoadError(Exception):
    pass


@dataclass
class LoadedModule:
    module: Module
    distribution: str | None
    source: str  # "registry:<url>", "local:<path>", "builtin"


@dataclass
class ModuleRegistry:
    modules: dict[str, LoadedModule] = field(default_factory=dict)
    aggregates: dict[str, AggregateSpec] = field(default_factory=dict)
    commands: dict[tuple[str, str], CommandSpec] = field(default_factory=dict)
    queries: dict[tuple[str, str], QuerySpec] = field(default_factory=dict)
    projections: dict[str, Projection] = field(default_factory=dict)
    reactions: list[ReactionSpec] = field(default_factory=list)
    background_tasks: list[BackgroundSpec] = field(default_factory=list)
    pages: dict[tuple[str, str], PageSpec] = field(default_factory=dict)
    # Extension points (V3-D63): "<namespace>.<point>" -> the items contributed, in load order.
    contributions: dict[str, list[Any]] = field(default_factory=dict)
    # Live topics (V3-D77): "<namespace>.<name>" -> LiveTopic.
    live_topics: dict[str, Any] = field(default_factory=dict)
    # Blob purposes (V3-D79): "<namespace>.<name>" -> BlobPurpose.
    blob_purposes: dict[str, Any] = field(default_factory=dict)

    def add(self, lm: LoadedModule) -> None:
        m = lm.module
        if m.namespace in self.modules:
            raise ModuleLoadError(f"Namespace {m.namespace!r} provided twice")
        self.modules[m.namespace] = lm
        for t, spec in m.aggregates.items():
            if t in self.aggregates:
                raise ModuleLoadError(f"Aggregate type {t!r} defined twice")
            self.aggregates[t] = spec
        self.commands.update(m.commands)
        for qn, q in m.queries.items():
            self.queries[(m.namespace, qn)] = q
        for pn, p in m.projections.items():
            self.projections[pn] = p
        self.reactions.extend(m.reactions.values())
        self.background_tasks.extend(m.background_tasks.values())
        for pn, pg in m.pages.items():
            self.pages[(m.namespace, pn)] = pg
        for bn, purpose in m.blob_purposes.items():
            self.blob_purposes[f"{m.namespace}.{bn}"] = purpose
        for tn, topic in m.live_topics.items():
            self.live_topics[f"{m.namespace}.{tn}"] = topic
        for point in m.extension_points:
            self.contributions.setdefault(f"{m.namespace}.{point}", [])
        for key, items in m.contributes.items():
            target, _, point = key.partition(".")
            owner = self.modules.get(target)
            if owner is None:  # requires orders loading: only a missing module gets here
                raise ModuleLoadError(f"{m.namespace} contributes to {key}, but module {target!r} is not loaded")
            cls = owner.module.extension_points.get(point)
            if cls is None:
                known = ", ".join(sorted(owner.module.extension_points)) or "none"
                raise ModuleLoadError(
                    f"{m.namespace} contributes to {key}: {target} has no such extension point ({known})"
                )
            for item in items:
                if not isinstance(item, cls):
                    raise ModuleLoadError(
                        f"{m.namespace} contributes {item!r} to {key}, which takes {cls.__module__}.{cls.__qualname__}"
                    )
            self.contributions[key].extend(items)

    def permissions(self) -> set[str]:
        """Every permission declared by the loaded modules."""
        return {p for lm in self.modules.values() for p in lm.module.used_permissions()}

    def owner_of(self, aggregate_type: str) -> str | None:
        spec = self.aggregates.get(aggregate_type)
        return spec.module if spec else None

    def projections_of(self, namespace: str) -> list[str]:
        return [n for n in self.projections if n.startswith(namespace + ".")]


def read_lock_sources(project_dir: Path) -> dict[str, dict] | None:
    lock = project_dir / "uv.lock"
    if not lock.is_file():
        return None
    data = tomllib.loads(lock.read_text())
    return {canonicalize_name(p["name"]): p.get("source", {}) for p in data.get("package", [])}


def _norm_url(u: str) -> str:
    return u.rstrip("/")


def check_provenance(
    module: Module, dist: str | None, settings: OrgSettings, lock_sources: dict[str, dict] | None
) -> str:
    if dist is None:
        if settings.allow_local_modules:
            return "local:unknown"
        raise ModuleLoadError(f"{module.namespace}: cannot determine the distribution providing it")
    if lock_sources is None:
        if settings.allow_local_modules:
            return "local:no-lockfile"
        raise ModuleLoadError(f"{module.namespace}: no uv.lock in {settings.project_dir}; refusing unpinned module")
    source = lock_sources.get(canonicalize_name(dist))
    if source is None:
        raise ModuleLoadError(f"{module.namespace}: distribution {dist!r} is not pinned in uv.lock")
    if "registry" in source:
        expected = settings.publisher_indexes(module.publisher)
        if _norm_url(source["registry"]) not in {_norm_url(u) for u in expected}:
            allowed = " or ".join(repr(u) for u in expected) or "an index (none configured)"
            raise ModuleLoadError(
                f"{module.namespace}: publisher {module.publisher!r} modules must come from "
                f"{allowed}, but {dist} was resolved from {source['registry']!r}"
            )
        return f"registry:{source['registry']}"
    if settings.allow_local_modules:
        return "local:" + str(next(iter(source.values()), ""))
    raise ModuleLoadError(
        f"{module.namespace}: {dist} comes from a non-registry source {source}; set allow_local_modules for development"
    )


def check_module(module: Module, settings: OrgSettings) -> None:
    if module.namespace in RESERVED_NAMESPACES:
        raise ModuleLoadError(f"Namespace {module.namespace!r} is reserved for tgzr.orgs.org's built-in modules")
    if module.publisher not in settings.trusted_publishers:
        raise ModuleLoadError(
            f"{module.namespace}: publisher {module.publisher!r} is not on the allowlist "
            f"({', '.join(sorted(settings.trusted_publishers)) or 'empty'})"
        )
    open_to_all = [
        s.name
        for s in (*module.queries.values(), *module.pages.values(), *module.commands.values())
        if s.permission == AUTHENTICATED
    ]
    if open_to_all:
        raise ModuleLoadError(
            f"{module.namespace}: {', '.join(open_to_all)} use {AUTHENTICATED!r}, which only built-in modules may use"
        )
    if MODULE_API_VERSION not in SpecifierSet(module.org_api):
        raise ModuleLoadError(
            f"{module.namespace} {module.version} supports org module API {module.org_api}, "
            f"this org provides {MODULE_API_VERSION}"
        )


def _order(loaded: list[LoadedModule]) -> list[LoadedModule]:
    by_ns = {lm.module.namespace: lm for lm in loaded}
    ordered: list[LoadedModule] = []
    state: dict[str, int] = {}

    def visit(ns: str, chain: tuple[str, ...]) -> None:
        if state.get(ns) == 2:
            return
        if state.get(ns) == 1:
            raise ModuleLoadError(f"Circular module requirements: {' -> '.join(chain + (ns,))}")
        state[ns] = 1
        for dep in by_ns[ns].module.requires:
            if dep not in by_ns:
                raise ModuleLoadError(f"{ns} requires module {dep!r}, which is not installed")
            visit(dep, chain + (ns,))
        state[ns] = 2
        ordered.append(by_ns[ns])

    for ns in sorted(by_ns):
        visit(ns, ())
    return ordered


def discover(settings: OrgSettings, eps: list[EntryPoint] | None = None) -> list[LoadedModule]:
    eps = eps if eps is not None else list(entry_points(group=ENTRY_POINT_GROUP))
    lock_sources = read_lock_sources(settings.project_dir)
    loaded = []
    for ep in eps:
        obj = ep.load()
        if not isinstance(obj, Module):
            raise ModuleLoadError(f"Entry point {ep.name} does not point to a tgzr.orgs.org Module")
        dist = ep.dist.name if ep.dist else None
        check_module(obj, settings)
        source = check_provenance(obj, dist, settings, lock_sources)
        loaded.append(LoadedModule(obj, dist, source))
    return loaded


def module_sources(settings: OrgSettings, eps: list[EntryPoint] | None = None) -> list[dict[str, Any]]:
    """Each installed module's distribution, publisher, the index its package was locked from
    (``registry``, None for a local source) and the indexes its publisher allows: what
    ``modules pin`` compares (no provenance check here: it is what pinning repairs)."""
    eps = eps if eps is not None else list(entry_points(group=ENTRY_POINT_GROUP))
    lock_sources = read_lock_sources(settings.project_dir) or {}
    rows: list[dict[str, Any]] = []
    for ep in eps:
        obj = ep.load()
        if not isinstance(obj, Module) or ep.dist is None:
            continue
        source = lock_sources.get(canonicalize_name(ep.dist.name)) or {}
        rows.append(
            {
                "namespace": obj.namespace,
                "dist": ep.dist.name,
                "publisher": obj.publisher,
                "registry": source.get("registry"),
                "indexes": settings.publisher_indexes(obj.publisher),
            }
        )
    return rows


def build_registry(
    settings: OrgSettings,
    modules: list[Module] | None = None,
    *,
    builtins: Iterable[Module] = (),
) -> ModuleRegistry:
    """``modules=None`` discovers installed modules through entry points (with
    provenance checks); an explicit list is for tests and embedding.
    ``builtins`` are tgzr.orgs.org's own modules (D46): always loaded, with
    only the module API check."""
    loaded = []
    for m in builtins:
        if m.namespace not in RESERVED_NAMESPACES:
            raise ModuleLoadError(f"Built-in module {m.namespace!r} must use a reserved namespace")
        if MODULE_API_VERSION not in SpecifierSet(m.org_api):
            raise ModuleLoadError(f"Built-in module {m.namespace!r} does not support module API {MODULE_API_VERSION}")
        loaded.append(LoadedModule(m, "tgzr.orgs.org", "core"))
    if modules is None:
        loaded += discover(settings)
    else:
        for m in modules:
            check_module(m, settings)
            loaded.append(LoadedModule(m, None, "builtin"))
    reg = ModuleRegistry()
    for lm in _order(loaded):
        reg.add(lm)
    return reg
