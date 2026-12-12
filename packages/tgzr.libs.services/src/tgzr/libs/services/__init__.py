"""Typed services for NiceApps, DCC plugins and scripts (V3-D48; D65).

A **contract** is an abstract subclass of :class:`Service`; an **implementation**
subclasses the contract. A **provider** offers implementations, a **consumer**
requires contracts, and each process binds every contract to one provider::

    # the base package: the contract and its default implementation
    class TicketService(Service):
        @abstractmethod
        def open_tickets(self) -> list[Ticket]: ...

    class DefaultTickets(TicketService):
        def open_tickets(self) -> list[Ticket]:
            return self.provider.context.session.query(...)

Three kinds of provider exist, one resolution per process:

* **NiceApps** (``app.provide`` / ``app.require``), in the client;
* **DCC plugins** (class attributes ``provides`` / ``requires``) and the DCC
  integration's ``PROVIDES``, in a DCC;
* **service packages**: a :class:`ServicePackage` given by an entry point of the
  ``tgzr.edge.services`` group, importing no UI toolkit. The client,
  ``tgzr run --with-services``, DCC runtimes and native apps load them.

The rules are the same everywhere:

* the highest :class:`ServicePriority` wins;
* two providers at the highest priority are a conflict: the consumers of the
  contract are refused, and the reason names both providers;
* a consumer of a contract nobody provides is refused, and so are the
  consumers of what it provides, and so on; providers that depend on each
  other through services in a cycle are refused;
* providers are set up before their consumers.

**The provider an implementation is built with** (:attr:`Service.provider`)
has a ``name`` and a ``context`` with ``session`` and ``entity``. Read them
when a method is called, never in ``__init__``: an implementation is built
once per process, and the client's entity changes when the user picks
another context. ``session`` is not always there: it is ``None`` in an offline
client and raises in a DCC that the TGZR agent did not start.

An implementation that only uses ``self.provider.name``,
``self.provider.context.session`` and ``self.provider.context.entity`` works
in every runtime. A service package's implementations get a provider with
exactly these, in the client too, so code using a runtime's own features
fails in the client's tests, not only later in a DCC.

This package has no dependencies: it runs inside DCCs too.
"""

from __future__ import annotations

import enum
import inspect
import logging
import traceback
from abc import ABC
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from importlib.metadata import EntryPoint, entry_points
from typing import Any, Generic, Protocol, TypeVar

__all__ = [
    "SERVICES_GROUP",
    "LoadedPackages",
    "PackageContext",
    "PackageProvider",
    "Provide",
    "Provider",
    "Provision",
    "Resolution",
    "Service",
    "ServiceConflict",
    "ServiceContext",
    "ServiceError",
    "ServiceMissing",
    "ServiceNotReady",
    "ServicePackage",
    "ServicePriority",
    "ServiceRef",
    "ServiceRegistry",
    "check_contract",
    "check_provision",
    "contract_name",
    "load_service_packages",
    "provisions_of",
    "resolve",
]

log = logging.getLogger("tgzr.libs.services")

SERVICES_GROUP = "tgzr.edge.services"


class ServiceError(LookupError):
    """A service cannot be given."""


class ServiceMissing(ServiceError):
    """No provider of the contract is loaded."""


class ServiceConflict(ServiceError):
    """Several providers of the contract have the highest priority."""


class ServiceNotReady(ServiceError):
    """The provider is not set up yet (``get()`` called too early)."""


class ServicePriority(enum.IntEnum):
    """Which implementation is bound when several providers offer a contract:
    the highest wins; two at the highest are a conflict."""

    DEFAULT = 0  # the base package's own implementation
    PROD = 1  # another provider's implementation (the default for app.provide and Provide)
    BETA = 2  # an implementation being tried
    DEV = 3  # an implementation being developed


class ServiceContext(Protocol):
    """What every runtime's context gives a service implementation."""

    @property
    def session(self) -> Any:
        """The org session (``tgzr.orgs.connect.OrgSession``): ``None`` in an offline
        client; raises in a DCC the TGZR agent did not start."""
        ...

    @property
    def entity(self) -> Any:
        """The context's entity (``tgzr.orgs.contract.builtins.entities.EntityRef``), or ``None``."""
        ...


class Provider(Protocol):
    """What an implementation is built with: a NiceApp, a DCC plugin, a DCC
    integration or a service package."""

    @property
    def name(self) -> str: ...

    @property
    def context(self) -> ServiceContext: ...


class Service(ABC):  # noqa: B024 - a contract is a subclass with abstract methods
    """Base class of a service contract. Subclass it with abstract methods
    (the contract), then subclass the contract (an implementation).
    An implementation is built once per process, with its provider."""

    provider: Provider
    app: Any  # the provider too: implementations written for NiceApps (D65) use self.app

    def __init__(self, provider: Any) -> None:
        self.provider = provider
        self.app = provider


S = TypeVar("S", bound=Service)


def contract_name(contract: type[Service]) -> str:
    return f"{contract.__module__}.{contract.__qualname__}"


@dataclass(frozen=True)
class Provide:
    """A declaration of an implementation, for providers declared by class
    attributes or objects (DCC plugins, service packages)::

        provides = (Provide(NamingService, StudioNaming),)  # PROD unless told otherwise
    """

    contract: type[Service]
    implementation: type[Service]
    priority: ServicePriority = ServicePriority.PROD


@dataclass(frozen=True)
class Provision:
    """A provider's implementation of a contract. ``app`` is the provider's
    name (the field kept its D65 name)."""

    app: str
    contract: type[Service]
    implementation: type[Service]
    priority: ServicePriority

    @property
    def provider(self) -> str:
        return self.app


def check_contract(who: str, contract: type[Service]) -> None:
    """``who`` starts the error: ``"app 'tickets'"``, ``"plugin 'symphony'"``..."""
    if not (inspect.isclass(contract) and issubclass(contract, Service)) or contract is Service:
        raise TypeError(f"{who}: a service contract must be a subclass of Service, got {contract!r}")


def check_provision(who: str, contract: type[Service], implementation: type[Service]) -> None:
    """Raises ``TypeError`` for a declaration that could never be bound."""
    check_contract(who, contract)
    if not (inspect.isclass(implementation) and issubclass(implementation, contract)):
        raise TypeError(f"{who}: {implementation!r} does not implement {contract_name(contract)}")
    if inspect.isabstract(implementation):
        missing = sorted(getattr(implementation, "__abstractmethods__", ()))
        raise TypeError(f"{who}: {implementation.__qualname__} is abstract (missing: {missing})")


def provisions_of(provider: str, provides: Iterable[Provide], *, who: str | None = None) -> list[Provision]:
    """``provides`` as provisions of ``provider``; raises ``TypeError`` for an
    invalid declaration and ``ValueError`` for a contract provided twice."""
    who = who or repr(provider)
    out: list[Provision] = []
    for p in provides:
        if not isinstance(p, Provide):
            raise TypeError(f"{who}: provides must hold Provide(...) declarations, got {p!r}")
        check_provision(who, p.contract, p.implementation)
        if any(o.contract is p.contract for o in out):
            raise ValueError(f"{who}: the service {p.contract.__qualname__} is provided twice")
        out.append(Provision(provider, p.contract, p.implementation, ServicePriority(p.priority)))
    return out


class ServiceRef(Generic[S]):
    """A consumer's handle on a contract: ``get()`` gives the bound
    implementation once its provider is set up."""

    def __init__(self, owner: Any, contract: type[S], lookup: Callable[[type[S]], S]) -> None:
        self.owner = owner
        self.app = owner  # D65
        self.contract = contract
        self._lookup = lookup

    def __repr__(self) -> str:
        return f"ServiceRef({getattr(self.owner, 'name', self.owner)!r}, {contract_name(self.contract)})"

    def get(self) -> S:
        """The implementation; raises :class:`ServiceNotReady`, :class:`ServiceMissing`
        or :class:`ServiceConflict` (and what the runtime raises before the owner is loaded)."""
        return self._lookup(self.contract)


# -- resolution ---------------------------------------------------------------------------


@dataclass
class Resolution:
    """Which provider each contract is bound to, the providers to refuse, and
    the order to set the others up in (providers first)."""

    bindings: dict[type[Service], Provision] = field(default_factory=dict[type[Service], Provision])
    conflicts: dict[type[Service], list[Provision]] = field(default_factory=dict[type[Service], list[Provision]])
    refused: dict[str, str] = field(default_factory=dict[str, str])  # provider name -> reason
    order: list[str] = field(default_factory=list[str])  # the providers kept, providers first


def _bind(
    provisions: Iterable[Provision],
) -> tuple[dict[type[Service], Provision], dict[type[Service], list[Provision]]]:
    by_contract: dict[type[Service], list[Provision]] = {}
    for p in provisions:
        by_contract.setdefault(p.contract, []).append(p)
    bindings: dict[type[Service], Provision] = {}
    conflicts: dict[type[Service], list[Provision]] = {}
    for contract, found in by_contract.items():
        top = max(p.priority for p in found)
        best = [p for p in found if p.priority == top]
        if len(best) == 1:
            bindings[contract] = best[0]
        else:
            conflicts[contract] = best
    return bindings, conflicts


def _cycle(start: str, deps: Mapping[str, Sequence[str]]) -> list[str] | None:
    """A dependency path from ``start`` back to itself, if any."""
    stack: list[tuple[str, list[str]]] = [(start, [start])]
    seen: set[str] = set()
    while stack:
        node, path = stack.pop()
        for d in deps.get(node, ()):
            if d == start:
                return [*path, start]
            if d not in seen:
                seen.add(d)
                stack.append((d, [*path, d]))
    return None


def resolve(
    providers: Sequence[str],
    provisions: Sequence[Provision],
    requirements: Mapping[str, Sequence[type[Service]]],
    fixed: Iterable[type[Service]] = (),
    *,
    kind: str = "provider",
) -> Resolution:
    """Bind contracts to providers among ``providers`` (in load order),
    refusing what cannot work. ``fixed`` contracts are given by the runtime
    itself (test overrides): they need no provider. ``kind`` names the
    providers in reasons ("app" in the client)."""
    fixed_set = set(fixed)
    alive = list(providers)
    refused: dict[str, str] = {}
    while True:
        live = set(alive)
        bindings, conflicts = _bind(p for p in provisions if p.app in live and p.contract not in fixed_set)
        newly: dict[str, str] = {}
        for name in alive:
            for contract in requirements.get(name, ()):
                if contract in fixed_set or contract in bindings:
                    continue
                if contract in conflicts:
                    who = ", ".join(f"{p.app} ({p.implementation.__qualname__})" for p in conflicts[contract])
                    newly[name] = (
                        f"requires the service {contract_name(contract)}: conflict between "
                        f"{who} at priority {conflicts[contract][0].priority.name}"
                    )
                else:
                    newly[name] = f"requires the service {contract_name(contract)}: no {kind} provides it"
                break
        deps = {
            name: [bindings[c].app for c in requirements.get(name, ()) if c in bindings and bindings[c].app != name]
            for name in alive
        }
        if not newly:
            for name in alive:
                path = _cycle(name, deps)
                if path is not None:
                    newly[name] = f"service dependency cycle: {' -> '.join(path)}"
        if not newly:
            break
        refused.update(newly)
        alive = [a for a in alive if a not in newly]

    # Providers first, otherwise load order (stable topological sort).
    order: list[str] = []
    placed: set[str] = set()
    pending = list(alive)
    while pending:
        for name in pending:
            if all(d in placed for d in deps[name]):
                order.append(name)
                placed.add(name)
                pending.remove(name)
                break
        else:  # cycles were refused above
            raise AssertionError(f"unordered providers: {pending}")
    return Resolution(bindings, conflicts, refused, order)


# -- the registry ---------------------------------------------------------------------------


class ServiceRegistry:
    """The bindings of one process: :meth:`resolve`, mark providers ready as
    the runtime sets them up, then :meth:`get` builds each implementation once,
    with its provider.

    ``overrides`` are implementations given for contracts instead of any
    provider's (tests: a fake service). ``kind`` names the providers in
    messages ("app" in the client)."""

    def __init__(self, overrides: Mapping[type[Service], Service] | None = None, *, kind: str = "provider") -> None:
        self.kind = kind
        self.overrides: dict[type[Service], Service] = dict(overrides or {})
        for contract, impl in self.overrides.items():
            if not isinstance(impl, contract):
                raise TypeError(f"services: {impl!r} is not a {contract_name(contract)}")
        self.resolution = Resolution()
        self._providers: dict[str, Any] = {}
        self._ready: set[str] = set()
        self._instances: dict[type[Service], Service] = {}

    def resolve(
        self,
        providers: Mapping[str, Any],
        provisions: Sequence[Provision],
        requirements: Mapping[str, Sequence[type[Service]]],
    ) -> Resolution:
        """Bind among ``providers`` (name -> the object implementations are built
        with, in load order). Implementations whose binding changed are built again."""
        previous = self.resolution.bindings
        self._providers = dict(providers)
        self.resolution = resolve(list(providers), provisions, requirements, fixed=self.overrides, kind=self.kind)
        for contract in list(self._instances):
            if self.resolution.bindings.get(contract) != previous.get(contract):
                del self._instances[contract]
        return self.resolution

    def set_ready(self, name: str, ready: bool = True) -> None:
        """``name`` is set up (or not any more: its implementations are dropped)."""
        if ready:
            self._ready.add(name)
            return
        self._ready.discard(name)
        for contract, provision in self.resolution.bindings.items():
            if provision.app == name:
                self._instances.pop(contract, None)

    def is_ready(self, name: str) -> bool:
        return name in self._ready

    def next_to_set_up(self) -> str | None:
        """The first provider of the resolution's order not set up yet."""
        return next((n for n in self.resolution.order if n not in self._ready), None)

    def get(self, contract: type[S]) -> S:
        """The implementation bound to ``contract``, built once with its provider;
        raises :class:`ServiceMissing`, :class:`ServiceConflict` or
        :class:`ServiceNotReady` (the provider is not set up yet)."""
        override = self.overrides.get(contract)
        if override is not None:
            return override  # type: ignore[return-value]
        instance = self._instances.get(contract)
        if instance is not None:
            return instance  # type: ignore[return-value]
        provision = self.resolution.bindings.get(contract)
        if provision is None:
            conflict = self.resolution.conflicts.get(contract)
            if conflict:
                raise ServiceConflict(
                    f"{contract_name(contract)}: provided by {[p.app for p in conflict]} "
                    f"at priority {conflict[0].priority.name}"
                )
            raise ServiceMissing(f"{contract_name(contract)}: no loaded {self.kind} provides it")
        if provision.app not in self._ready:
            raise ServiceNotReady(f"{contract_name(contract)}: its provider {provision.app!r} is not set up yet")
        instance = provision.implementation(self._providers[provision.app])
        self._instances[contract] = instance
        return instance  # type: ignore[return-value]


# -- service packages -----------------------------------------------------------------------


@dataclass(frozen=True)
class ServicePackage:
    """What a ``tgzr.edge.services`` entry point gives: services usable in
    every runtime. The module defining it must not import a UI toolkit::

        # pyproject.toml: [project.entry-points."tgzr.edge.services"]
        # studio_naming = "studio_naming.services:package"
        package = ServicePackage(
            "studio_naming",
            provides=(Provide(NamingService, StudioNaming),),
            requires=(),
        )

    ``runtimes``: where the package applies, among ``"client"``, ``"dcc"``,
    ``"script"`` and ``"app"`` (code inside a native app, V3-D70) (empty:
    everywhere). A package for one runtime is skipped elsewhere, not refused (for
    example a printing UI for scripts only).
    """

    name: str
    provides: Sequence[Provide] = ()
    requires: Sequence[type[Service]] = ()
    runtimes: Sequence[str] = ()

    def applies_to(self, runtime: str | None) -> bool:
        return runtime is None or not self.runtimes or runtime in self.runtimes

    def provisions(self) -> list[Provision]:
        return provisions_of(self.name, self.provides, who=f"service package {self.name!r}")


class PackageContext:
    """A service package's context: ``session`` and ``entity`` only, read from
    the runtime when asked."""

    def __init__(self, session: Callable[[], Any], entity: Callable[[], Any]) -> None:
        self._session = session
        self._entity = entity

    @property
    def session(self) -> Any:
        return self._session()

    @property
    def entity(self) -> Any:
        return self._entity()


class PackageProvider:
    """A service package as the provider its implementations are built with."""

    def __init__(self, package: ServicePackage, context: ServiceContext) -> None:
        self.package = package
        self.name = package.name
        self.context = context

    def __repr__(self) -> str:
        return f"PackageProvider({self.name!r})"


@dataclass
class LoadedPackages:
    """The service packages of a group: those loaded, and those refused
    (entry point name -> reason)."""

    packages: list[ServicePackage] = field(default_factory=list[ServicePackage])
    refused: dict[str, str] = field(default_factory=dict[str, str])


def _short_error(e: BaseException) -> str:
    last = traceback.extract_tb(e.__traceback__)[-1:] if e.__traceback__ else []
    where = f" ({last[0].filename.rsplit('/', 1)[-1].rsplit(chr(92), 1)[-1]}:{last[0].lineno})" if last else ""
    return f"{type(e).__name__}: {e}{where}"


def load_service_packages(
    group: str = SERVICES_GROUP, *, eps: Iterable[EntryPoint] | None = None, runtime: str | None = None
) -> LoadedPackages:
    """Import the service packages of ``group`` (sorted by entry point name)
    that apply to ``runtime`` (``"client"``, ``"dcc"``, ``"script"``; None: all).
    A package that fails to import, is not a :class:`ServicePackage`, declares
    an invalid service or reuses a name is refused with its reason; the others load."""
    loaded = LoadedPackages()
    names: set[str] = set()
    for ep in sorted(eps if eps is not None else entry_points(group=group), key=lambda e: e.name):
        try:
            obj = ep.load()
        except Exception as e:  # noqa: BLE001 - contained: listed with the reason
            loaded.refused[ep.name] = f"import failed: {_short_error(e)}"
            continue
        if not isinstance(obj, ServicePackage):
            loaded.refused[ep.name] = f"not a ServicePackage: {obj!r}"
            continue
        if not obj.applies_to(runtime):
            continue
        if obj.name in names:
            loaded.refused[ep.name] = f"the service package name {obj.name!r} is already used"
            continue
        try:
            obj.provisions()
            for contract in obj.requires:
                check_contract(f"service package {obj.name!r}", contract)
        except (TypeError, ValueError) as e:
            loaded.refused[ep.name] = str(e)
            continue
        names.add(obj.name)
        loaded.packages.append(obj)
    for name, reason in loaded.refused.items():
        log.error("service package %s refused: %s", name, reason)
    return loaded
