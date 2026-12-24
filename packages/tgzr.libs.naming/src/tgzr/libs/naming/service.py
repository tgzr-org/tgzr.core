"""``NamingService``: naming for NiceApps, scripts and native apps (V3-D64).

::

    naming = ctx.service(NamingService)                       # a native app
    path = naming.file(entity_id, FileSpec(name="comp", version=12, ext="exr"))

    naming = app.require(NamingService)                       # a NiceApp: it blocks (org queries)
    folder = await run.io_bound(naming.get().folder, entity_id)

This package's service package provides it everywhere (client, scripts, native apps) with the
provider's org session. It has no ``PROD`` override: a top-level entity (or the org root) chooses
its scheme in settings (``naming.scheme``), the only way to choose.
"""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Sequence

from tgzr.libs.services import Provide, Service, ServicePackage, ServicePriority
from tgzr.orgs.contract.builtins.entities import EntityRow

from .naming import Located, Naming, Problem
from .scheme import FileSpec, NamingError, SceneSpec

__all__ = ["SERVICES", "NamingService", "SessionNamingService"]


class NamingService(Service):
    """Entity <-> path (see :class:`tgzr.libs.naming.Naming`). Every method asks the org,
    blocking: call it from a thread in a NiceApp. Errors are :class:`NamingError`."""

    @abstractmethod
    def naming(self) -> Naming:
        """The :class:`Naming` of the provider's org session."""

    def folder(self, entity_id: str) -> str:
        return self.naming().folder(entity_id)

    def file(self, entity_id: str, spec: FileSpec) -> str:
        return self.naming().file(entity_id, spec)

    def entity_of(self, path: str, *, allow_partial_match: bool = False) -> Located:
        return self.naming().entity_of(path, allow_partial_match=allow_partial_match)

    def scene_path(self, entity_id: str, spec: SceneSpec | None = None) -> tuple[str, ...]:
        return self.naming().scene_path(entity_id, spec)

    def entity_of_scene(self, top_level_id: str, segments: Sequence[str]) -> tuple[EntityRow, SceneSpec]:
        return self.naming().entity_of_scene(top_level_id, segments)

    def check(self, top_level_id: str) -> list[Problem]:
        return self.naming().check(top_level_id)


class SessionNamingService(NamingService):
    """Over the provider's org session, read at each call (the client's may change)."""

    _naming: Naming | None = None

    def naming(self) -> Naming:
        session = self.provider.context.session
        if session is None:
            raise NamingError("no org session: naming needs one (start from the desktop or the agent)")
        if self._naming is None or self._naming.session is not session:
            self._naming = Naming(session)
        return self._naming


SERVICES = ServicePackage(
    "tgzr.libs.naming",
    provides=(Provide(NamingService, SessionNamingService, ServicePriority.DEFAULT),),
)
