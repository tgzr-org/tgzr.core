"""Services between apps (D65, client API 2.5), from :mod:`tgzr.libs.services` (V3-D48).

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
            return self.provider.context.session.query(...)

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

Everything here is :mod:`tgzr.libs.services`, re-exported (the same objects).
The client also binds the service packages of the ``tgzr.edge.services``
entry point group (:class:`ServicePackage`), always set up before the apps.
"""

from __future__ import annotations

from tgzr.libs.services import (
    SERVICES_GROUP,
    PackageProvider,
    Provide,
    Provision,
    Resolution,
    Service,
    ServiceConflict,
    ServiceError,
    ServiceMissing,
    ServiceNotReady,
    ServicePackage,
    ServicePriority,
    ServiceRef,
    ServiceRegistry,
    check_contract,
    check_provision,
    contract_name,
    load_service_packages,
    resolve,
)

__all__ = [
    "SERVICES_GROUP",
    "PackageProvider",
    "Provide",
    "Provision",
    "Resolution",
    "Service",
    "ServiceConflict",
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
    "resolve",
]
