"""Services for the DCC services tests (V3-D48): contracts, implementations, plugins."""

from __future__ import annotations

from abc import abstractmethod

from tgzr.dcc.core.plugins import DccPlugin
from tgzr.dcc.core.runtime import DccContext
from tgzr.libs.services import Provide, Service, ServicePackage, ServicePriority

ORDER: list[str] = []  # register order, reset by the tests


class Naming(Service):
    @abstractmethod
    def shot(self, code: str) -> str: ...


class DefaultNaming(Naming):
    def shot(self, code: str) -> str:
        return code


class StudioNaming(Naming):
    def shot(self, code: str) -> str:
        return f"studio:{code} by {self.provider.name}"


class OtherNaming(Naming):
    def shot(self, code: str) -> str:
        return f"other:{code}"


class Greeter(Service):
    @abstractmethod
    def hello(self) -> str: ...


class PackageGreeter(Greeter):
    def hello(self) -> str:
        return f"hello from {self.provider.name} in {self.provider.context.entity.label}"


class Missing(Service):
    @abstractmethod
    def nothing(self) -> None: ...


class AConsumer(DccPlugin):
    """Sorted first by entry point name, but registers after its provider."""

    name = "a_consumer"
    requires = (Naming,)

    def register(self, ctx: DccContext) -> None:
        ORDER.append(self.name)
        self.seen = ctx.service(Naming).shot("SH010")


class ZProvider(DccPlugin):
    name = "z_provider"
    provides = (Provide(Naming, StudioNaming),)

    def register(self, ctx: DccContext) -> None:
        ORDER.append(self.name)


class RivalProvider(DccPlugin):
    name = "rival"
    provides = (Provide(Naming, OtherNaming),)

    def register(self, ctx: DccContext) -> None:
        ORDER.append(self.name)


class NeedsMissing(DccPlugin):
    name = "needs_missing"
    requires = (Missing,)

    def register(self, ctx: DccContext) -> None:
        ORDER.append(self.name)


class GreeterUser(DccPlugin):
    name = "greeter_user"
    requires = (Greeter,)

    def register(self, ctx: DccContext) -> None:
        ORDER.append(self.name)
        self.seen = ctx.service(Greeter).hello()


DEFAULTS = (Provide(Naming, DefaultNaming, ServicePriority.DEFAULT),)
GREETINGS = ServicePackage("greetings", provides=(Provide(Greeter, PackageGreeter),))
