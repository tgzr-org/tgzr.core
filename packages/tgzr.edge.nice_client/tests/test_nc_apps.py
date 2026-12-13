"""Client API 3 for NiceApps: the context, ``@on_context_change``, the
version range, the builtin apps built per client (no module-level state)."""

from __future__ import annotations

from importlib.metadata import EntryPoint

import pytest
from nc_helpers import client_runtime
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.plugins import CLIENT_API_VERSION, ENTRY_POINT_GROUP, load_plugins

SHOT = EntityRef("e1", "shot", "SH010", "PX / EP03 / SH010")


def test_client_api_is_3():
    assert CLIENT_API_VERSION == "3.5"
    assert NiceApp("x").client_api == ">=3,<4"


def test_a_client_api_2_app_is_refused():
    report = load_plugins([EntryPoint("old", "nc_old_app:OldPlugin", ENTRY_POINT_GROUP)])
    assert report.loaded == []
    [refused] = report.refused
    assert "client API" in refused.reason and "3.5" in refused.reason


async def test_on_context_change_and_context_entity():
    app = NiceApp("ctx")
    seen: list[EntityRef | None] = []

    @app.on_context_change
    async def changed(entity: EntityRef | None) -> None:
        seen.append(entity)

    rt = client_runtime("https://org.test", None, plugins=[app])
    assert app.context.entity is None
    app.context.set_entity(SHOT)
    assert app.context.entity == SHOT
    import asyncio

    for _ in range(20):
        if seen:
            break
        await asyncio.sleep(0.01)
    assert seen == [SHOT]
    assert rt.context.recent == [SHOT]
    # kept in the manage/context user document
    stored = rt.require_apps().documents.read(("manage", "context"))
    assert stored is not None and stored.content["entity"]["code"] == "SH010"


def test_the_context_is_restored_from_its_document():
    rt = client_runtime("https://org.test", None)
    rt.context.set(SHOT)
    documents = rt.require_apps().documents
    rt2 = client_runtime("https://org.test", None)
    rt2.require_apps().documents._memory.update(documents._memory)  # same machine, another client
    rt2.context.bind_document(rt2.require_apps().get_app("manage").documents["context"])
    assert rt2.context.entity == SHOT


def test_builtin_apps_are_per_client():
    a = client_runtime("https://a.test", None)
    b = client_runtime("https://b.test", None)
    ma, mb = a.require_apps().get_app("manage"), b.require_apps().get_app("manage")
    assert ma is not mb
    assert ma.context.org_url == "https://a.test" and mb.context.org_url == "https://b.test"


def test_context_properties():
    app = NiceApp("props")
    rt = client_runtime("https://org.test", None, plugins=[app], window="headless")
    assert app.context.runtime is rt
    assert app.context.session is None and app.context.agent is None
    assert app.context.host.kind == "headless"
    assert not hasattr(app.context, "native")


@pytest.mark.parametrize("name", ["apps", "manage"])
def test_builtin_names_are_reserved(name):
    assert name in [a.name for a in client_runtime("https://org.test", None).require_apps().apps]


def test_entity_ref_is_the_contracts():
    from tgzr.edge.nice_client import context
    from tgzr.orgs.contract.builtins import entities

    assert context.EntityRef is entities.EntityRef  # V3-D51


def test_a_service_package_is_bound_in_the_client():
    """V3-D48: a tgzr.edge.services package, set up before the apps, with a narrow context."""
    from abc import abstractmethod

    from tgzr.edge.nice_client.app_manager import NiceAppManager
    from tgzr.edge.nice_client.plugins import LoadedPlugin, PluginReport
    from tgzr.edge.nice_client.runtime import ClientRuntime
    from tgzr.edge.nice_client.services import Provide, Service, ServicePackage

    class Where(Service):
        @abstractmethod
        def here(self) -> str: ...

    class PackageWhere(Where):
        def here(self) -> str:
            entity = self.provider.context.entity
            return entity.label if entity else "nowhere"

    app = NiceApp("where_user")
    where = app.require(Where)
    rt = ClientRuntime(org_url="https://org.test")
    manager = NiceAppManager(
        PluginReport(loaded=[LoadedPlugin(app, "test", "test", "0")]),
        packages=[ServicePackage("wherever", provides=(Provide(Where, PackageWhere),))],
    )
    manager.setup(rt)
    assert where.get().here() == "nowhere"
    rt.context.set(SHOT)
    assert where.get().here() == SHOT.label  # read at call time
    assert not hasattr(where.get().provider.context, "host")  # only session and entity
    assert manager.resolution.order[0] == "wherever"


def test_a_service_package_named_like_an_app_is_refused():
    from tgzr.edge.nice_client.app_manager import NiceAppManager
    from tgzr.edge.nice_client.plugins import LoadedPlugin, PluginReport
    from tgzr.edge.nice_client.runtime import ClientRuntime
    from tgzr.edge.nice_client.services import ServicePackage

    app = NiceApp("twin")
    manager = NiceAppManager(PluginReport(loaded=[LoadedPlugin(app, "t", "t", "0")]), packages=[ServicePackage("twin")])
    manager.setup(ClientRuntime(org_url="https://org.test"))
    assert manager.refused_packages == {"twin": "the name 'twin' is an app's"}


def test_app_context_settings_are_cached_until_settings_change():
    """V3-D49: app.context.settings(ref) for the current context, cached per (entity, key)."""
    from types import SimpleNamespace

    from pydantic import BaseModel
    from tgzr.orgs.contract import SettingsKeyRef

    class Shot(BaseModel):
        fps: float = 24.0

    ref = SettingsKeyRef[Shot]("acme.shot")
    asked: list[tuple[str | None, str]] = []

    class Session:
        def settings_explain(self, r, entity_id):
            asked.append((entity_id, r.name))
            return SimpleNamespace(values={"fps": 25.0 if entity_id else 24.0})

    app = NiceApp("settings_user")
    rt = client_runtime("https://org.test", None, plugins=[app])
    rt.session = Session()  # type: ignore[assignment]
    assert app.context.settings(ref).fps == 24.0  # no context: the org root's
    rt.context.set(SHOT)
    assert app.context.settings(ref).fps == 25.0
    assert app.context.settings(ref).fps == 25.0
    assert asked == [(None, "acme.shot"), (SHOT.id, "acme.shot")]  # the second read came from the cache
    manage = rt.require_apps().get_app("manage")
    [handler] = [h for h in manage.org_event_handlers if "settings.Value" in h.stream_types]
    handler.fn([])  # an org event: settings changed
    app.context.settings(ref)
    assert len(asked) == 3
