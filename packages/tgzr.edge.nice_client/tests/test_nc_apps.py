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
    assert CLIENT_API_VERSION == "3.0"
    assert NiceApp("x").client_api == ">=3,<4"


def test_a_client_api_2_app_is_refused():
    report = load_plugins([EntryPoint("old", "nc_old_app:OldPlugin", ENTRY_POINT_GROUP)])
    assert report.loaded == []
    [refused] = report.refused
    assert "client API" in refused.reason and "3.0" in refused.reason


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
