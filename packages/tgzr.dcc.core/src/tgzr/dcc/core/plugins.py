"""DCC plugins (dcc.md "Inside the DCC") and their services (V3-D48).

Plugins are found through the entry point group ``tgzr.dcc.<name>.plugins``;
each points to a :class:`DccPlugin` subclass (``BlenderPlugin``...). A plugin
that fails to import, has the wrong ``dcc_api``, declares an invalid service,
requires a service nothing provides or fails to register is **refused and
listed** with its reason; the DCC keeps running.

A plugin with ``default_enabled = False`` (the reference plugins) loads only
when the context's environment names it in ``TGZR_DCC_PLUGINS`` (comma
separated), which an org sets in its spec's ``env``.

**Services:** a plugin declares what it provides and requires as class
attributes, read before any ``register``::

    class SymphonyTools(BlenderPlugin):
        name = "symphony"
        provides = (Provide(NamingService, StudioNaming),)  # PROD unless told otherwise
        requires = (WorkFiles,)

        def register(self, ctx: BlenderContext) -> None:
            files = ctx.service(WorkFiles)

The integration's ``PROVIDES`` (defaults, usually at ``DEFAULT`` priority) and
the service packages of the ``tgzr.edge.services`` group take part in the same
resolution. Loading is three steps: import every plugin class, resolve, then
register providers before consumers, whatever their entry point names.
"""

from __future__ import annotations

import os
import traceback
from abc import ABC, abstractmethod
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from importlib.metadata import EntryPoint, entry_points
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import Version
from tgzr.libs.services import (
    PackageContext,
    PackageProvider,
    Provide,
    Provision,
    Service,
    ServicePackage,
    ServiceRegistry,
    check_contract,
    provisions_of,
)

if TYPE_CHECKING:
    from .runtime import DccContext

__all__ = [
    "DCC_API",
    "DccPlugin",
    "IntegrationProvider",
    "PluginRecord",
    "enabled_names",
    "load_plugins",
    "unload_plugins",
]

DCC_API = "1.1"  # the DCC integration API this tgzr.dcc.core provides; 1.1: services, entries, ctx.settings (0.328)

State = Literal["loaded", "refused", "disabled"]


class DccPlugin(ABC):
    """Subclassed per DCC: ``BlenderPlugin``, later ``MayaPlugin``..."""

    name: str = ""
    dcc_api: str = ">=1,<2"  # checked like a NiceApp's client_api
    default_enabled: bool = True
    provides: ClassVar[Sequence[Provide]] = ()  # services this plugin implements (V3-D48)
    requires: ClassVar[Sequence[type[Service]]] = ()  # services this plugin uses
    context: DccContext  # set by the runtime before register: the provider's context

    @abstractmethod
    def register(self, ctx: DccContext) -> None: ...

    def unregister(self) -> None:  # noqa: B027 - optional: what ctx.register_class did is undone anyway
        """Undo what ``register`` did beyond ``ctx`` helpers (those are undone automatically)."""


class IntegrationProvider:
    """The DCC integration as the provider of its ``PROVIDES`` (defaults)."""

    def __init__(self, name: str, context: DccContext) -> None:
        self.name = name
        self.context = context


@dataclass
class PluginRecord:
    name: str
    state: State
    reason: str = ""
    dist: str | None = None
    plugin: DccPlugin | None = None

    def to_json(self) -> dict[str, str | None]:
        return {"name": self.name, "state": self.state, "reason": self.reason, "dist": self.dist}


def enabled_names(environ: dict[str, str] | None = None) -> set[str]:
    raw = (environ if environ is not None else os.environ).get("TGZR_DCC_PLUGINS", "")
    return {n.strip() for n in raw.split(",") if n.strip()}


def _short_error(e: BaseException) -> str:
    last = traceback.extract_tb(e.__traceback__)[-1:] if e.__traceback__ else []
    where = f" ({last[0].filename.rsplit('/', 1)[-1].rsplit(chr(92), 1)[-1]}:{last[0].lineno})" if last else ""
    return f"{type(e).__name__}: {e}{where}"


@dataclass
class _Candidate:
    plugin: DccPlugin
    dist: str | None
    provisions: list[Provision]


def load_plugins(
    group: str,
    ctx: DccContext,
    base: type[DccPlugin] = DccPlugin,
    *,
    eps: Iterable[EntryPoint] | None = None,
    enabled: set[str] | None = None,
    packages: Sequence[ServicePackage] = (),
    defaults: Sequence[Provide] = (),
    integration: str = "integration",
) -> list[PluginRecord]:
    """Load and register every plugin of ``group``; failures are contained.

    ``defaults`` are the integration's ``PROVIDES`` (provider ``integration``),
    ``packages`` the service packages of the process. The registry is set on
    ``ctx`` (``ctx.service(contract)``)."""
    enabled = enabled_names() if enabled is None else enabled
    api = Version(DCC_API)
    records: list[PluginRecord] = []
    candidates: dict[str, _Candidate] = {}
    for ep in sorted(eps if eps is not None else entry_points(group=group), key=lambda e: e.name):
        dist = ep.dist.name if ep.dist else None
        try:
            obj = ep.load()
        except Exception as e:  # noqa: BLE001 - contained: listed in the TGZR menu
            records.append(PluginRecord(ep.name, "refused", f"import failed: {_short_error(e)}", dist))
            continue
        if not (isinstance(obj, type) and issubclass(obj, base)):
            records.append(PluginRecord(ep.name, "refused", f"not a {base.__name__} subclass", dist))
            continue
        name = obj.name or ep.name
        if not obj.default_enabled and name not in enabled and ep.name not in enabled:
            records.append(PluginRecord(name, "disabled", "not enabled for this context (TGZR_DCC_PLUGINS)", dist))
            continue
        try:
            accepted = SpecifierSet(obj.dcc_api).contains(api, prereleases=True)
        except InvalidSpecifier:
            accepted = False
        if not accepted:
            records.append(PluginRecord(name, "refused", f"needs dcc_api {obj.dcc_api}, this is {DCC_API}", dist))
            continue
        if name in candidates or name == integration:
            records.append(PluginRecord(name, "refused", f"another plugin is named {name!r}", dist))
            continue
        try:
            provisions = provisions_of(name, obj.provides, who=f"plugin {name!r}")
            for contract in obj.requires:
                check_contract(f"plugin {name!r}", contract)
            plugin = obj()
        except Exception as e:  # noqa: BLE001
            records.append(PluginRecord(name, "refused", f"invalid declaration: {_short_error(e)}", dist))
            continue
        plugin.context = ctx
        candidates[name] = _Candidate(plugin, dist, provisions)

    registry = ServiceRegistry(kind="plugin")
    ctx.bind_services(registry)
    fixed: dict[str, Any] = {}
    fixed_provisions: list[Provision] = []
    requirements: dict[str, list[type[Service]]] = {}
    if defaults:
        fixed[integration] = IntegrationProvider(integration, ctx)
        fixed_provisions += provisions_of(integration, defaults, who=f"integration {integration!r}")
    context = PackageContext(lambda: ctx.session, lambda: ctx.entity)
    for package in packages:
        if not package.applies_to("dcc"):
            continue
        if package.name in candidates or package.name in fixed:
            records.append(PluginRecord(package.name, "refused", f"service package: the name {package.name!r} is used"))
            continue
        fixed[package.name] = PackageProvider(package, context)
        fixed_provisions += package.provisions()
        requirements[package.name] = list(package.requires)
    for name in fixed:
        registry.set_ready(name)

    while True:
        providers = fixed | {n: c.plugin for n, c in candidates.items()}
        provisions = [p for p in fixed_provisions if p.app in fixed] + [
            p for c in candidates.values() for p in c.provisions
        ]
        reqs = {n: r for n, r in requirements.items() if n in fixed} | {
            n: list(c.plugin.requires) for n, c in candidates.items()
        }
        resolution = registry.resolve(providers, provisions, reqs)
        for name, reason in resolution.refused.items():
            if name in candidates:
                c = candidates.pop(name)
                records.append(PluginRecord(name, "refused", reason, c.dist))
            else:  # a service package
                fixed.pop(name, None)
                records.append(PluginRecord(name, "refused", f"service package: {reason}"))
        name = registry.next_to_set_up()
        if name is None:
            break
        c = candidates[name]
        registry.set_ready(name)
        try:
            with ctx.owned_by(name):
                c.plugin.register(ctx)
        except Exception as e:  # noqa: BLE001
            ctx.cleanup(name)
            registry.set_ready(name, False)
            del candidates[name]
            records.append(PluginRecord(name, "refused", f"register failed: {_short_error(e)}", c.dist))
            continue
        records.append(PluginRecord(name, "loaded", "", c.dist, c.plugin))
    return records


def unload_plugins(records: list[PluginRecord], ctx: DccContext) -> None:
    """Unregister the loaded plugins; their services (and the defaults bound with
    them) are gone until plugins load again."""
    ctx.bind_services(None)
    for record in reversed(records):
        if record.state != "loaded" or record.plugin is None:
            continue
        try:
            record.plugin.unregister()
        except Exception as e:  # noqa: BLE001
            ctx.warnings.append(f"{record.name}: unregister failed: {_short_error(e)}")
        ctx.cleanup(record.name)
        record.state = "disabled"
        record.reason = "unregistered"
        record.plugin = None
