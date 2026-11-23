"""Services between apps (D65, client API 2.5).

An app offers a **service** to other apps: a contract (an abstract subclass
of :class:`Service`) and an implementation. Other apps require the base
app's package (a pip requirement: its version range is the contract's
version), import the contract and ask the client for its implementation.
Several apps may implement the same contract; the client binds the one with
the highest :class:`ServicePriority`::

    # tickets_app (the base app): the contract and its default implementation
    class TicketService(Service):
        @abstractmethod
        def open_tickets(self) -> list[Ticket]: ...

    class DefaultTickets(TicketService):
        def open_tickets(self) -> list[Ticket]:
            return self.app.context.session.query(...)

    app.provide(TicketService, DefaultTickets, priority=ServicePriority.DEFAULT)

    # acme_tickets (requires tickets_app): another implementation
    app.provide(TicketService, AcmeTickets)          # PROD: replaces the default

    # dashboard (requires tickets_app): a consumer
    tickets = app.require(TicketService)             # at module level
    tickets.get().open_tickets()                     # typed: a TicketService

* The implementation is built once per process, on the first ``get()``, with
  its provider app (``Service.__init__(app)``): it uses that app's context.
* Two providers at the highest priority are a conflict: the apps requiring the
  contract are refused, with both providers named, until one is removed.
* An app requiring a contract nobody provides is refused, and so are the apps
  that require the services it provides, and so on. Apps that depend on each
  other through services in a cycle are refused.
* Providers are set up, started and connected before their consumers. A
  provider refused in ``@setup`` refuses its consumers, unless another
  provider of the contract remains (then that one is bound).
* ``get()`` raises :class:`ServiceNotReady` until the provider's ``@setup``
  ran: calling it from a module's top level is an error.
"""

from __future__ import annotations

import enum
import inspect
from abc import ABC
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Generic, TypeVar

if TYPE_CHECKING:
    from tgzr.edge.nice_client.apps import NiceApp

__all__ = [
    "Provision",
    "Resolution",
    "Service",
    "ServiceConflict",
    "ServiceError",
    "ServiceMissing",
    "ServiceNotReady",
    "ServicePriority",
    "ServiceRef",
    "contract_name",
    "resolve",
]


class ServiceError(LookupError):
    """A service cannot be given."""


class ServiceMissing(ServiceError):
    """No loaded app provides the contract."""


class ServiceConflict(ServiceError):
    """Several providers of the contract have the highest priority."""


class ServiceNotReady(ServiceError):
    """The provider app is not set up yet (``get()`` called too early)."""


class ServicePriority(enum.IntEnum):
    """Which implementation the client binds when several apps provide a
    contract: the highest wins; two at the highest are a conflict."""

    DEFAULT = 0  # the base app's own implementation
    PROD = 1  # another app's implementation (the default for app.provide)
    BETA = 2  # an implementation being tried
    DEV = 3  # an implementation being developed


class Service(ABC):  # noqa: B024 - a contract is a subclass with abstract methods
    """Base class of a service contract. Subclass it with abstract methods
    (the contract), then subclass the contract (an implementation).
    An implementation is built by the client with its provider app."""

    def __init__(self, app: NiceApp) -> None:
        self.app = app


S = TypeVar("S", bound=Service)


def contract_name(contract: type[Service]) -> str:
    return f"{contract.__module__}.{contract.__qualname__}"


@dataclass(frozen=True)
class Provision:
    """An app's implementation of a contract (``app.provide``)."""

    app: str
    contract: type[Service]
    implementation: type[Service]
    priority: ServicePriority


def check_contract(app: str, contract: type[Service]) -> None:
    if not (inspect.isclass(contract) and issubclass(contract, Service)) or contract is Service:
        raise TypeError(f"app {app!r}: a service contract must be a subclass of Service, got {contract!r}")


def check_provision(app: str, contract: type[Service], implementation: type[Service]) -> None:
    """Raises ``TypeError`` for a declaration the client could never bind."""
    check_contract(app, contract)
    if not (inspect.isclass(implementation) and issubclass(implementation, contract)):
        raise TypeError(f"app {app!r}: {implementation!r} does not implement {contract_name(contract)}")
    if inspect.isabstract(implementation):
        missing = sorted(getattr(implementation, "__abstractmethods__", ()))
        raise TypeError(f"app {app!r}: {implementation.__qualname__} is abstract (missing: {missing})")


class ServiceRef(Generic[S]):
    """A consumer's handle on a contract (``app.require``): ``get()`` gives
    the bound implementation once the client set its provider up."""

    def __init__(self, app: NiceApp, contract: type[S]) -> None:
        self.app = app
        self.contract = contract

    def __repr__(self) -> str:
        return f"ServiceRef({self.app.name!r}, {contract_name(self.contract)})"

    def get(self) -> S:
        """The implementation; raises :class:`ServiceNotReady`,
        :class:`ServiceMissing` or :class:`ServiceConflict`, and
        :class:`~tgzr.edge.nice_client.apps.AppNotLoaded` before the client loaded the app."""
        return self.app.context.manager.service(self.contract)


# -- resolution ---------------------------------------------------------------------------


@dataclass
class Resolution:
    """Which provider each contract is bound to, the apps to refuse, and the
    order to set the others up in (providers first)."""

    bindings: dict[type[Service], Provision] = field(default_factory=dict)
    conflicts: dict[type[Service], list[Provision]] = field(default_factory=dict)
    refused: dict[str, str] = field(default_factory=dict)  # app name -> reason
    order: list[str] = field(default_factory=list)  # the apps kept, providers first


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
    apps: Sequence[str],
    provisions: Sequence[Provision],
    requirements: Mapping[str, Sequence[type[Service]]],
    fixed: Iterable[type[Service]] = (),
) -> Resolution:
    """Bind contracts to providers among ``apps`` (in load order), refusing
    what cannot work. ``fixed`` contracts are given by the client itself
    (test overrides): they need no provider."""
    fixed_set = set(fixed)
    alive = list(apps)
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
                    newly[name] = f"requires the service {contract_name(contract)}: no app provides it"
                break
        if not newly:
            deps = {
                name: [bindings[c].app for c in requirements.get(name, ()) if c in bindings and bindings[c].app != name]
                for name in alive
            }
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
            raise AssertionError(f"unordered apps: {pending}")
    return Resolution(bindings, conflicts, refused, order)
