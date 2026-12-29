"""``StorageService``: storages for NiceApps, scripts and native apps (V3-D63).

::

    storage = app.require(StorageService)                     # a NiceApp
    files = await storage.get().pull("renders", "shots/sh010")

    from tgzr.orgs.connect.script import current              # a script, inside a native app
    files = asyncio.run(current.service(StorageService).pull("renders", "shots/sh010"))

The Storage app provides it in the client; this package's service package provides it to
scripts and native apps (runtime ``script``: ``tgzr run --with-services``), with this
person's configuration under ``TGZR_HOME``. A studio overrides either at ``PROD``.
"""

from __future__ import annotations

import asyncio
from abc import abstractmethod
from pathlib import Path

from tgzr.libs.services import Provide, Service, ServicePackage, ServicePriority
from tgzr.orgs.connect import person_of
from tgzr.orgs.connect.home import home_from_env, person_apps_dir
from tgzr.orgs.modules.storage.contract import StorageRow

from .plugin import Entry, StorageError
from .storages import Progress, Storages

__all__ = ["SERVICES", "BoundStorageService", "ScriptStorageService", "StorageService", "storages_folder"]


def storages_folder(apps_dir: Path) -> Path:
    """A person's storage configuration on this computer: ``<their apps dir>/storage``."""
    return apps_dir / "storage"


class StorageService(Service):
    """Operations on the org's storages, by name (see :class:`tgzr.libs.storage.Storage`).
    Blocking work runs in a thread; ``on_progress`` is called from it."""

    @abstractmethod
    async def storages(self) -> list[StorageRow]: ...

    @abstractmethod
    async def list(self, storage: str, path: str = "") -> list[Entry]: ...

    @abstractmethod
    async def create(self, storage: str, path: str, *, folder: bool = False) -> None: ...

    @abstractmethod
    async def pull(
        self, storage: str, path: str = "", *, force: bool = False, on_progress: Progress | None = None
    ) -> list[str]:
        """See :meth:`Storage.pull`: raises :class:`Conflict` unless ``force``."""

    @abstractmethod
    async def push(
        self, storage: str, path: str = "", *, force: bool = False, on_progress: Progress | None = None
    ) -> list[str]:
        """See :meth:`Storage.push`: raises :class:`Conflict` unless ``force``."""

    @abstractmethod
    async def delete(self, storage: str, path: str) -> None: ...


class BoundStorageService(StorageService):
    """The implementation over :class:`Storages`; subclasses say where it comes from."""

    @abstractmethod
    def storages_api(self) -> Storages:
        """The :class:`Storages` of the provider's org and this computer."""

    async def storages(self) -> list[StorageRow]:
        return await asyncio.to_thread(lambda: self.storages_api().definitions())

    async def list(self, storage: str, path: str = "") -> list[Entry]:
        def work() -> list[Entry]:
            with self.storages_api().storage(storage) as s:
                return s.list(path)

        return await asyncio.to_thread(work)

    async def create(self, storage: str, path: str, *, folder: bool = False) -> None:
        def work() -> None:
            with self.storages_api().storage(storage) as s:
                s.create(path, folder=folder)

        await asyncio.to_thread(work)

    async def pull(
        self, storage: str, path: str = "", *, force: bool = False, on_progress: Progress | None = None
    ) -> list[str]:
        def work() -> list[str]:
            with self.storages_api().storage(storage) as s:
                return s.pull(path, force=force, on_progress=on_progress)

        return await asyncio.to_thread(work)

    async def push(
        self, storage: str, path: str = "", *, force: bool = False, on_progress: Progress | None = None
    ) -> list[str]:
        def work() -> list[str]:
            with self.storages_api().storage(storage) as s:
                return s.push(path, force=force, on_progress=on_progress)

        return await asyncio.to_thread(work)

    async def delete(self, storage: str, path: str) -> None:
        def work() -> None:
            with self.storages_api().storage(storage) as s:
                s.delete(path)

        await asyncio.to_thread(work)


class ScriptStorageService(BoundStorageService):
    """Scripts and native apps: the session of ``script.current``, the home in ``TGZR_HOME``."""

    _api: Storages | None = None

    def storages_api(self) -> Storages:
        session = self.provider.context.session
        if session is None:
            raise StorageError("no org session: storages need one (start the script with the agent)")
        if self._api is None or self._api.session is not session:
            person = person_of(session.tokens.access_token())
            if person is None:
                raise StorageError("the session does not say whose it is: no storage configuration to use")
            folder = storages_folder(person_apps_dir(home_from_env(), session.org_url, person))
            self._api = Storages(session.org_url, folder, session)
        return self._api


SERVICES = ServicePackage(
    "tgzr.libs.storage",
    provides=(Provide(StorageService, ScriptStorageService, ServicePriority.DEFAULT),),
    runtimes=("script", "app"),  # scripts and native apps (V3-D70)
)
