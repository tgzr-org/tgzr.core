"""Contracts, implementations and service packages for the tgzr.libs.services tests."""

from __future__ import annotations

from abc import abstractmethod

from tgzr.libs.services import Provide, Service, ServicePackage


class Tickets(Service):
    @abstractmethod
    def count(self) -> int: ...


class DefaultTickets(Tickets):
    def count(self) -> int:
        return 1


class AcmeTickets(Tickets):
    def count(self) -> int:
        return 2


class Board(Service):
    @abstractmethod
    def title(self) -> str: ...


class TicketBoard(Board):
    def title(self) -> str:
        return f"board of {self.provider.name}"


package = ServicePackage("acme", provides=(Provide(Tickets, AcmeTickets),))
not_a_package = object()
twin = ServicePackage("acme", provides=(Provide(Board, TicketBoard),))
abstract = ServicePackage("abstract", provides=(Provide(Tickets, Tickets),))
