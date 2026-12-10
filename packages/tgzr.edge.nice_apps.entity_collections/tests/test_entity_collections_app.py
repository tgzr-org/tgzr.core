"""The Entity Collections app in the client's shell (NiceGUI's user simulation), against a live
org with its module: the list, a collection at an entity, a view's table, the actions."""

from __future__ import annotations

from importlib.metadata import entry_points
from typing import Any

import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.entity_collections.server
import tgzr.orgs.modules.tasks.server
from nc_helpers import FakeAgent, client_runtime, until, wait_until
from nc_live import *  # noqa: F403 - the live org fixtures
from nicegui.testing import User
from tgzr.edge.nice_apps.entity_collections import EntityCollectionsPlugin
from tgzr.edge.nice_apps.entity_collections.app import app
from tgzr.edge.nice_client.actions import run_action
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP
from tgzr.edge.nice_client.ui import build_ui, prepare
from tgzr.libs.entity_collections import EntityViewAt
from tgzr.orgs.modules.entity_collections.contract import EntityViewRef
from tgzr.orgs.org.auth import system_principal

URL = "/apps/entity_collections"
A = system_principal("test")


@pytest.fixture
def first_party_modules():
    return [
        tgzr.orgs.modules.directory.server.module,
        tgzr.orgs.modules.tasks.server.module,
        tgzr.orgs.modules.entity_collections.server.module,
    ]


def test_the_entry_point_is_declared():
    [ep] = [e for e in entry_points(group=ENTRY_POINT_GROUP) if e.name == "entity_collections"]
    assert ep.load() is EntityCollectionsPlugin
    assert EntityCollectionsPlugin().get_app() is app
    assert list(app.pages) == ["/", "/collection/{collection_id}", "/view/{view_id}"]
    assert sorted(app.action_contexts) == [
        "collection_menu",
        "member_menu",
        "view_menu",
    ]


@pytest.fixture
def started(nc_live, org, issuer):
    """alice's client (an org admin), the org's entities (code -> id), PX as the context."""
    url, ids = nc_live
    rt = client_runtime(url, issuer.token(sub="alice"), plugins=[app], agent=FakeAgent())
    prepare(rt)
    build_ui(rt)
    assert rt.session is not None and rt.session.signed_in()
    wait_until(lambda: rt.document_push is not None and rt.document_push.connected)  # the org events
    rt.context.set(EntityRef(ids["PX"], "project", "PX", "PX"))
    yield rt, ids
    if rt.document_push is not None:
        rt.document_push.stop()
    if rt.document_sync is not None:
        rt.document_sync.cancel()


def create(org, root: str, members: list[str], name: str = "Week 50") -> str:
    payload = {"type": "entity_collections.basic", "root_id": root, "name": name, "members": members}
    cid = org.commands.execute(A, "entity_collections.EntityCollection", "create", payload).aggregate_id
    org.catch_up()  # the next command reads the projection
    return cid


def change(org, cid: str, at: str, *ops: dict) -> None:
    payload = {"collection_id": cid, "entity_id": at, "operations": list(ops)}
    org.commands.execute(A, "entity_collections.Level", "change", payload)
    org.catch_up()


def members(rt, cid: str, at: str) -> list[str] | None:
    """The members' codes; None while the org's projection has not seen the collection yet."""
    from tgzr.orgs.contract import ProblemError
    from tgzr.orgs.modules.entity_collections import contract

    try:
        seen = rt.session.query(contract.contents, {"collection_id": cid, "entity_id": at})
    except ProblemError:
        return None
    return [m.entity.code for m in seen.members]


async def test_the_list_and_a_collection_at_an_entity(user: User, started, org):
    rt, ids = started
    cid = create(org, ids["PX"], [ids["T1"], ids["T2"]])
    await user.open(URL)
    await user.should_see(marker="ec-row-Week 50", retries=60)
    await user.open(f"{URL}/collection/{cid}?at={ids['PX']}")
    await user.should_see(marker="ec-member-T1", retries=60)
    await user.should_see(marker="ec-member-T2")
    user.find(marker="ec-member-T1-remove").click()
    await until(lambda: members(rt, cid, ids["PX"]) == ["T2"], timeout=10)
    await user.should_not_see(marker="ec-member-T1", retries=60)

    # a value set elsewhere shows with its origin, and resets to the inherited one
    change(org, cid, ids["PX"], {"op": "set_member_attributes", "entity_id": ids["T2"], "values": {"status": "done"}})
    await user.should_see(marker="ec-member-T2-reset", retries=60)  # the org's event, no reload
    user.find(marker="ec-member-T2-reset").click()
    await user.should_not_see(marker="ec-member-T2-reset", retries=60)


async def test_a_view_table_seen_from_an_entity(user: User, started, org):
    rt, ids = started
    cid = create(org, ids["PX"], [ids["T2"]])
    change(org, cid, ids["PX"], {"op": "set_member_attributes", "entity_id": ids["T2"], "values": {"status": "done"}})
    columns = [{"kind": "entity", "field": "code"}, {"kind": "collection", "collection_id": cid, "field": "status"}]
    payload = {"root_id": ids["PX"], "name": "Tasks", "criteria": {"type": "task"}, "columns": columns}
    vid = org.commands.execute(A, "entity_collections.EntityView", "create", payload).aggregate_id
    org.catch_up()
    await user.open(f"{URL}/view/{vid}?at={ids['PX']}")
    await user.should_see(marker="ec-view-name", retries=60)
    await user.should_see(marker="ec-cell-T1-0")
    await user.should_see("done")  # T2's status in the collection
    await user.should_see("2 entities")


class ByName(dict):
    """ask() answers keyed by the model's class name (the actions build their models per call)."""

    def __contains__(self, model: object) -> bool:
        return getattr(model, "__name__", None) in self.keys()

    def __getitem__(self, model: Any) -> Any:
        return model(**dict.__getitem__(self, model.__name__))


async def test_actions_add_to_collection_and_make_collection(user: User, started, org):
    rt, ids = started
    cid = create(org, ids["PX"], [])
    manager = rt.apps
    t1 = EntityRef(ids["T1"], "task", "T1", "PX / T1")
    result = await run_action(
        manager,
        "entity_collections.add_to_collection",
        context="manage.context",
        item=t1,
        answers=ByName({"Collection": {"choice": "Week 50"}}),
    )
    assert "added to Week 50" in (result.message or "")
    await until(lambda: members(rt, cid, ids["PX"]) == ["T1"], timeout=10)

    payload = {"root_id": ids["PX"], "name": "Tasks", "criteria": {"type": "task", "order_by": ["-code"]}}
    vid = org.commands.execute(A, "entity_collections.EntityView", "create", payload).aggregate_id
    org.catch_up()
    item = EntityViewAt(EntityViewRef(vid, "Tasks"), EntityRef(ids["PX"], "project", "PX", "PX"))
    result = await run_action(
        manager,
        "entity_collections.make_collection",
        context="entity_collections.view_menu",
        item=item,
        answers=ByName({"MakeCollection": {"name": "From tasks", "type": "Basic"}}),
    )
    assert result.navigate_to is not None and "/collection/" in result.navigate_to
    made = result.navigate_to.split("/collection/")[1].split("?")[0]
    await until(lambda: members(rt, made, ids["PX"]) == ["T2", "T1"], timeout=10)  # the view's order
