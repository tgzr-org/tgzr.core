"""The ``NativeAppsService`` contract (V3-D61): other apps run native apps through it.

A consumer depends on ``tgzr.edge.nice_apps.native_apps`` and requires the contract::

    from tgzr.edge.nice_apps.native_apps.services import NativeAppsService

    native = app.require(NativeAppsService)

    async def open_scene(path: str) -> None:
        record = await native.get().open(path, app.context.entity)  # None: the user cancelled

The caller always gives the entity. A run that cannot start raises a
``tgzr.libs.native_apps.NativeAppError`` saying what to install or configure.

``entry="package.module:function"`` calls a function of the run's environment once the app
started (apps whose plugin runs entries: Blender). In the background the app then exits with
its code; wait for the end with the agent, then read the file the function wrote to
``TGZR_RUN_RESULT`` (the record's ``result``)::

    record = await native.get().run("blender", entity, [path], background=True, entry="studio.batch:build")
    done = await run.io_bound(app.context.agent.process, record["id"], wait=60)
    # done["exit_code"], done["result"]: a path on this computer

``env={"NAME": "value"}`` gives the run variables of its own (a request for the app's
code), set over the settings' variables; ``TGZR_*`` names are refused::

    await native.get().open(path, entity, env={"STUDIO_REQUEST": json.dumps(request)})
"""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.services import Service

__all__ = ["AppInfo", "NativeAppsService"]


class AppInfo(BaseModel):
    """An installed native app."""

    name: str
    title: str
    extensions: list[str]
    versions: dict[str, str | None]  # version -> its Python version


class NativeAppsService(Service):
    """Native apps installed in this client."""

    @abstractmethod
    def apps(self) -> list[AppInfo]: ...

    @abstractmethod
    def apps_for(self, path: str) -> list[str]:
        """The names of the apps opening ``path`` (its extension)."""

    @abstractmethod
    async def run(
        self,
        app: str,
        entity: EntityRef | str,
        files: Sequence[str] = (),
        *,
        background: bool = False,
        entry: str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Start ``app`` in ``entity``'s context; the agent's run record."""

    @abstractmethod
    async def open(
        self,
        path: str,
        entity: EntityRef | str,
        *,
        background: bool = False,
        entry: str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> dict[str, Any] | None:
        """Open ``path`` with its app. Several apps and no setting: the user chooses in a
        dialog (None: cancelled); without a window, ``AmbiguousApp`` is raised."""
