"""The Entity Collections app in the client's shell (NiceGUI's user simulation), against a live
org with its module: the list, a collection at an entity, a view's table, the actions."""

from __future__ import annotations

from importlib.metadata import entry_points
from typing import Any

import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.entity_collections.server
import tgzr.orgs.modules.entity_settings_example.server
import tgzr.orgs.modules.status.server
import tgzr.orgs.modules.tasks.server
from nc_helpers import FakeAgent, client_runtime, until, wait_until
from nc_live import *  # noqa: F403 - the live org fixtures
from nicegui.testing import User
from tgzr.edge.nice_apps.entity_collections import EntityCollectionsPlugin
from tgzr.edge.nice_apps.entity_collections.app import app
from tgzr.edge.nice_client.actions import ActionCtx, ActionResult, run_action
from tgzr.edge.nice_client.apps import NiceApp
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
        tgzr.orgs.modules.status.server.module,
        tgzr.orgs.modules.entity_settings_example.server.module,  # a color settings field
    ]


def test_the_entry_point_is_declared():
    [ep] = [e for e in entry_points(group=ENTRY_POINT_GROUP) if e.name == "entity_collections"]
    assert ep.load() is EntityCollectionsPlugin
    assert EntityCollectionsPlugin().get_app() is app
    assert list(app.pages) == ["/", "/collections", "/views", "/collection/{collection_id}", "/view/{view_id}"]
    assert sorted(app.action_contexts) == [
        "collection_menu",
        "member_entity",
        "member_menu",
        "view_menu",
    ]


# Another app's action written for an entity (as Show in Entity Browser): in the members' menus
elsewhere = NiceApp("elsewhere", client_api=">=3.4,<4")


@elsewhere.action("look", title="Look", contexts=["entity_collections.member_entity"], item=EntityRef)
def look(ctx: ActionCtx) -> ActionResult:
    return ActionResult.notify(f"Looking at {ctx.item.code}")


@pytest.fixture
def started(nc_live, org, issuer):
    """alice's client (an org admin), the org's entities (code -> id), PX as the context."""
    url, ids = nc_live
    rt = client_runtime(url, issuer.token(sub="alice"), plugins=[app, elsewhere], agent=FakeAgent())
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
    await user.open(URL)  # home: the collections and the views side by side
    await user.should_see(marker="ec-row-Week 50", retries=60)
    await user.should_see(marker="ec-no-view")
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
    await user.should_see("Week 50.status")  # a collection column's header names the collection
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


async def test_new_view_picks_entity_types_and_holding_clears(user: User, started, org):
    rt, ids = started
    cid = create(org, ids["PX"], [ids["T2"]])
    await user.open(f"{URL}/views")
    await user.should_see(marker="ec-containing", retries=60)
    assert user.find(marker="ec-containing").elements.pop().props.get("clearable") is True

    user.find(marker="ec-new-view").click()
    await user.should_see(marker="ec-new-view-dialog", retries=60)
    types = user.find(marker="ec-view-types").elements.pop()
    assert {"project", "task"} <= set(types.options)  # the org's entity types
    assert types.props.get("use-input") is True  # typing completes, as Add members
    types.set_value(["task"])
    user.find(marker="ec-view-preview-button").click()
    await user.should_see(marker="ec-preview-T1", retries=60)
    await user.should_see(marker="ec-preview-T2")
    assert "loading" not in user.find(marker="ec-view-preview-button").elements.pop().props

    member_field = user.find(marker="ec-view-member-field").elements.pop()
    assert member_field.options == []  # no collection: no member fields
    user.find(marker="ec-view-source").elements.pop().set_value(cid)
    assert "status" in member_field.options  # the collection type's member fields

    user.find(marker="ec-view-source").elements.pop().set_value("")
    user.find(marker="ec-view-name").elements.pop().set_value("Mine")
    user.find(marker="ec-view-create").click()
    await user.should_see("View created", retries=60)
    created = [e for e in org.store.read(after=0, limit=10_000) if e.data.get("name") == "Mine"]
    assert [c["field"] for c in created[-1].data["columns"]] == ["path", "status"]


def a_view(org, ids, columns: list, group_by: list | None = None) -> str:
    payload = {"root_id": ids["PX"], "name": "Tasks", "criteria": {"type": "task"}, "columns": columns}
    if group_by is not None:
        payload["group_by"] = group_by
    vid = org.commands.execute(A, "entity_collections.EntityView", "create", payload).aggregate_id
    org.catch_up()
    return vid


def stored_group_by(org, vid: str) -> list:
    return [e.data["group_by"] for e in org.store.read(after=0, limit=10_000) if e.aggregate_id == vid][-1]


def stored_columns(org, vid: str) -> list:
    return [e.data["columns"] for e in org.store.read(after=0, limit=10_000) if e.aggregate_id == vid][-1]


def my_layout(vid: str) -> Any:
    from tgzr.edge.nice_apps.entity_collections.app import layouts

    return layouts.load().views.get(vid)


async def test_group_by_yours_then_the_view_default_then_revert(user: User, started, org):
    rt, ids = started
    org.commands.execute(A, "entities.Entity", "change_status", {"status": "wip"}, ids["T1"])
    org.commands.execute(A, "entities.Entity", "change_status", {"status": "done"}, ids["T2"])
    org.catch_up()
    vid = a_view(org, ids, [{"kind": "entity", "field": "code"}, {"kind": "entity", "field": "path"}])
    await user.open(f"{URL}/view/{vid}?at={ids['PX']}")
    await user.should_see("PX/T1", retries=60)  # the path column
    await user.should_not_see(marker="ec-group-yours")

    # group by status, for me only
    user.find(marker="ec-group-button").click()
    await user.should_see(marker="ec-group-dialog", retries=60)
    await user.should_see("The view's default.")
    await user.should_not_see(marker="ec-group-revert")
    user.find(marker="ec-group-entity-field").elements.pop().set_value("status")
    user.find(marker="ec-group-add").click()
    await user.should_see(marker="ec-group-row-0", retries=60)
    user.find(marker="ec-group-apply").click()
    await user.should_see(marker="ec-group-yours", retries=60)  # the badge on Group by
    await user.should_see(marker="ec-group-0-done")  # done (T2) before wip (T1)
    await user.should_see("status: wip (1)")
    assert my_layout(vid).group_by == [{"kind": "entity", "field": "status", "title": ""}]
    assert my_layout(vid).columns is None  # the view's columns
    assert stored_group_by(org, vid) == []  # the view is unchanged

    # save it as the view's default from the dialog: no longer mine
    user.find(marker="ec-group-button").click()
    await user.should_see("Yours, only for you.", retries=60)
    user.find(marker="ec-group-save-default").click()
    await until(lambda: stored_group_by(org, vid) == [{"kind": "entity", "field": "status", "title": ""}], timeout=10)
    await user.should_not_see(marker="ec-group-yours", retries=60)
    assert my_layout(vid) is None
    await user.should_see(marker="ec-group-0-done")

    # mine again (not grouped), then revert to the default
    user.find(marker="ec-group-button").click()
    await user.should_see(marker="ec-group-row-0", retries=60)
    user.find(marker="ec-group-remove-0").click()
    await user.should_see(marker="ec-group-none", retries=60)
    user.find(marker="ec-group-apply").click()
    await user.should_see(marker="ec-group-yours", retries=60)
    await user.should_not_see(marker="ec-group-0-done")
    user.find(marker="ec-group-button").click()
    await user.should_see(marker="ec-group-revert", retries=60)
    user.find(marker="ec-group-revert").click()
    await user.should_see(marker="ec-group-0-done", retries=60)
    await user.should_not_see(marker="ec-group-yours")


async def test_columns_are_mine_until_saved_as_the_view_default(user: User, started, org):
    from nicegui import ui

    rt, ids = started
    columns = [{"kind": "entity", "field": "code"}, {"kind": "entity", "field": "path"}]
    vid = a_view(org, ids, columns)
    await user.open(f"{URL}/view/{vid}?at={ids['PX']}")
    await user.should_see(marker="ec-column-button", retries=60)
    await user.should_not_see(marker="ec-column-yours")
    user.find(marker="ec-column-button").click()
    await user.should_see(marker="ec-column-row-1", retries=60)
    listing = user.find(marker="ec-column-list").elements.pop()
    second = user.find(marker="ec-column-row-1").elements.pop()
    event = {"item_id": second.id, "from_id": listing.id, "to_id": listing.id, "old_index": 1, "new_index": 0}
    user.find(marker="ec-column-list").trigger("sortend", event)
    await user.should_see(marker="ec-column-row-0", retries=60)
    assert [
        lbl.text
        for lbl in user.find(marker="ec-column-row-0").elements.pop().descendants()
        if isinstance(lbl, ui.label)
    ] == ["entity: path"]

    # applied: mine only, the cells follow
    user.find(marker="ec-column-apply").click()
    await user.should_see(marker="ec-column-yours", retries=60)
    await user.should_see(marker="ec-cell-T1-0")
    assert [c["field"] for c in my_layout(vid).columns] == ["path", "code"]
    assert [c["field"] for c in stored_columns(org, vid)] == ["code", "path"]  # the view is unchanged
    assert user.find(marker="ec-cell-T1-0").elements.pop().text == "PX/T1"

    # saved as the view's default: no longer mine
    user.find(marker="ec-column-button").click()
    await user.should_see(marker="ec-column-save-default", retries=60)
    user.find(marker="ec-column-save-default").click()
    await until(lambda: [c["field"] for c in stored_columns(org, vid)] == ["path", "code"], timeout=10)
    await user.should_not_see(marker="ec-column-yours", retries=60)
    assert my_layout(vid) is None


async def test_each_column_kind_shows_its_own_inputs_and_a_collection_is_picked(user: User, started, org):
    rt, ids = started
    cid = create(org, ids["PX"], [ids["T2"]])
    vid = a_view(org, ids, [{"kind": "entity", "field": "code"}])
    await user.open(f"{URL}/view/{vid}?at={ids['PX']}")
    await user.should_see(marker="ec-column-button", retries=60)
    user.find(marker="ec-column-button").click()
    await user.should_see(marker="ec-column-dialog", retries=60)

    row = user.find(marker="ec-column-kind").elements.pop().parent_slot.parent  # find() skips hidden ones
    inputs = {m.removeprefix("ec-column-"): e for e in row.descendants() for m in e._markers}

    def visible(name: str) -> bool:
        return inputs[name].visible

    assert user.find(marker="ec-column-entity-field").elements.pop().options == [
        "code",
        "name",
        "type",
        "status",
        "path",
    ]
    assert [
        n for n in ("entity-field", "path", "key", "settings-field", "collection", "member-field") if visible(n)
    ] == ["entity-field"]
    user.find(marker="ec-column-kind").elements.pop().set_value("collection")
    assert [
        n for n in ("entity-field", "path", "key", "settings-field", "collection", "member-field") if visible(n)
    ] == [
        "collection",
        "member-field",
    ]
    source = user.find(marker="ec-column-collection").elements.pop()
    assert source.options == {cid: "Week 50"}  # the collections visible from the view's root
    source.set_value(cid)
    member_field = user.find(marker="ec-column-member-field").elements.pop()
    assert "status" in member_field.options  # the collection type's member fields
    member_field.set_value("status")
    user.find(marker="ec-column-add").click()
    await user.should_see("collection: Week 50.status", retries=60)
    user.find(marker="ec-column-save-default").click()  # added: nothing to confirm
    await until(
        lambda: (
            stored_columns(org, vid)[-1] == {"kind": "collection", "collection_id": cid, "field": "status", "title": ""}
        ),
        timeout=10,
    )


async def test_leaving_with_a_column_edited_and_not_added_asks(user: User, started, org):
    rt, ids = started
    vid = a_view(org, ids, [{"kind": "entity", "field": "code"}])
    await user.open(f"{URL}/view/{vid}?at={ids['PX']}")
    await user.should_see(marker="ec-column-button", retries=60)
    user.find(marker="ec-column-button").click()
    await user.should_see(marker="ec-column-dialog", retries=60)
    user.find(marker="ec-column-entity-field").elements.pop().set_value("path")  # not added

    user.find(marker="ec-column-apply").click()
    await user.should_see(marker="ec-column-discard-dialog", retries=60)
    user.find(marker="ec-column-keep-editing").click()
    await user.should_not_see(marker="ec-column-discard-dialog", retries=60)
    await user.should_see(marker="ec-column-dialog")  # still editing

    user.find(marker="ec-column-apply").click()
    await user.should_see(marker="ec-column-discard-dialog", retries=60)
    user.find(marker="ec-column-discard").click()
    await until(lambda: my_layout(vid) is not None, timeout=10)
    assert [c["field"] for c in my_layout(vid).columns] == ["code"]  # applied without the edited one


async def test_a_slow_view_shows_a_spinner_and_can_be_cancelled(user: User, started, org, monkeypatch):
    import threading

    from tgzr.edge.nice_apps.entity_collections import pages

    rt, ids = started
    vid = a_view(org, ids, [{"kind": "entity", "field": "code"}])
    go = threading.Event()
    real = pages._load_view

    def slow(*args):
        go.wait(10)
        return real(*args)

    monkeypatch.setattr(pages, "_load_view", slow)
    await user.open(f"{URL}/view/{vid}?at={ids['PX']}")
    await user.should_see(marker="ec-view-cancel", retries=60)
    user.find(marker="ec-view-cancel").click()
    await user.should_see(marker="ec-view-cancelled", retries=60)
    await user.should_not_see(marker="ec-view-cancel")

    go.set()
    user.find(marker="ec-view-load").click()
    await user.should_see(marker="ec-cell-T1-0", retries=60)
    await user.should_not_see(marker="ec-view-cancel")


async def test_the_sources_switch_is_kept(user: User, started, org):
    from tgzr.edge.nice_apps.entity_collections.app import layouts

    rt, ids = started
    vid = a_view(org, ids, [{"kind": "entity", "field": "code"}])
    await user.open(f"{URL}/view/{vid}?at={ids['PX']}")
    await user.should_see(marker="ec-show-sources", retries=60)
    switch = user.find(marker="ec-show-sources").elements.pop()
    assert switch.value is False  # hidden by default
    switch.set_value(True)
    await until(lambda: layouts.load().show_sources is True, timeout=10)


async def test_groups_fold_and_unfold(user: User, started, org):
    rt, ids = started
    org.commands.execute(A, "entities.Entity", "change_status", {"status": "wip"}, ids["T1"])
    org.catch_up()
    vid = a_view(org, ids, [{"kind": "entity", "field": "code"}], group_by=[{"kind": "entity", "field": "status"}])
    await user.open(f"{URL}/view/{vid}?at={ids['PX']}")
    await user.should_see(marker="ec-group-0-wip", retries=60)
    await user.should_see(marker="ec-cell-T1-0")
    user.find(marker="ec-group-0-wip").click()
    await user.should_not_see(marker="ec-cell-T1-0", retries=60)
    await user.should_see(marker="ec-group-0-wip")  # its header stays, with its count
    await user.should_see(marker="ec-cell-T2-0")  # the other group is open
    user.find(marker="ec-group-0-wip").click()
    await user.should_see(marker="ec-cell-T1-0", retries=60)


async def test_the_seen_from_path_goes_up_and_down(user: User, started, org):
    rt, ids = started
    vid = a_view(org, ids, [{"kind": "entity", "field": "code"}])
    await user.open(f"{URL}/view/{vid}?at={ids['PX']}")
    await user.should_see("2 entities", retries=60)
    user.find(marker="ec-seen-from-under-0").click()  # the children of PX
    await user.should_see(marker="ec-seen-from-child-T1", retries=60)
    user.find(marker="ec-seen-from-child-T1").click()
    await user.should_see(marker="ec-seen-from-crumb-1", retries=60)  # PX / T1
    assert user.find(marker="ec-seen-from-crumb-1").elements.pop().text == "T1"
    user.find(marker="ec-seen-from-crumb-0").click()  # back up to PX
    await user.should_not_see(marker="ec-seen-from-crumb-1", retries=60)
    await user.should_see("2 entities")


async def test_an_empty_cell_is_edited_by_clicking_the_cell(user: User, started, org):
    rt, ids = started
    vid = a_view(org, ids, [{"kind": "attribute", "path": "notes"}])
    await user.open(f"{URL}/view/{vid}?at={ids['PX']}")
    await user.should_see(marker="ec-cell-T1-0-edit", retries=60)
    assert user.find(marker="ec-cell-T1-0").elements.pop().text == ""  # nothing to click but the cell
    user.find(marker="ec-cell-T1-0-edit").click()
    await user.should_see(marker="ec-cell-dialog", retries=60)
    user.find(marker="ec-cell-input").type("first take")
    user.find(marker="ec-cell-save").click()
    await user.should_see("first take", retries=60)


async def test_a_settings_cell_is_edited_as_in_the_settings_app(user: User, started, org):
    """A color field gets a color picker and its value is set at the entity; a cascading map
    is edited in the Settings app."""
    from nicegui import ui

    rt, ids = started
    vid = a_view(
        org,
        ids,
        [
            {"kind": "settings", "key": "entity_settings_example.look", "field": "color"},
            {"kind": "settings", "key": "status.scheme", "field": "by_type"},
        ],
    )
    await user.open(f"{URL}/view/{vid}?at={ids['PX']}")
    await user.should_see(marker="ec-cell-T1-0-edit", retries=60)
    user.find(marker="ec-cell-T1-0-edit").click()
    await user.should_see(marker="ec-cell-editor", retries=60)
    [picker] = user.find(ui.color_input).elements
    picker.set_value("#ff0000")
    user.find(marker="ec-cell-save").click()

    def color() -> object:
        params = {"entity_id": ids["T1"], "key": "entity_settings_example.look"}
        return org.queries.run(A, "settings", "effective", params).values["color"]

    await until(lambda: color() == "#ff0000", timeout=10)
    await user.should_see("#ff0000", retries=60)  # drawn again
    await user.should_not_see(marker="ec-cell-dialog", retries=60)

    await user.should_see(marker="ec-cell-T1-1-edit", retries=60)
    user.find(marker="ec-cell-T1-1-edit").click()
    await user.should_see(marker="ec-cell-cascading", retries=60)
    await user.should_not_see(marker="ec-cell-save")


async def test_a_status_cell_offers_the_scheme_of_the_entity(user: User, started, org):
    """The status module (V3-D75): tasks follow the basic scheme, so T1's status is chosen,
    with each status's color, which the cell then shows."""
    rt, ids = started
    org.commands.execute(
        A,
        "settings.Value",
        "set",
        {"entity_id": None, "key": "status.scheme", "values": {"by_type": {"task": "basic"}}},
    )
    org.catch_up()
    vid = a_view(org, ids, [{"kind": "entity", "field": "status"}])
    await user.open(f"{URL}/view/{vid}?at={ids['PX']}")
    await user.should_see(marker="ec-cell-T1-0-edit", retries=60)
    user.find(marker="ec-cell-T1-0-edit").click()
    await user.should_see(marker="ec-cell-status", retries=60)
    [choice] = user.find(marker="ec-cell-status").elements
    assert list(choice.options) == ["", "todo", "in_progress", "done", "cancel"]
    choice.set_value("in_progress")
    user.find(marker="ec-cell-save").click()
    await until(lambda: org.queries.run(A, "entities", "get", {"id": ids["T1"]}).status == "in_progress", timeout=10)
    await until(lambda: user.find(marker="ec-cell-T1-0-color").elements.pop().text_color == "blue", timeout=10)


async def test_a_cell_shows_the_value_asked_for_until_written(user: User, started, org, monkeypatch):
    """While the write runs: the value asked for, with the pending mark, the cell taking no
    click; refused: the old value again."""
    import threading

    from tgzr.edge.nice_apps.entity_collections import pages

    rt, ids = started
    org.commands.execute(
        A,
        "settings.Value",
        "set",
        {"entity_id": None, "key": "status.scheme", "values": {"by_type": {"task": "basic"}}},
    )
    org.catch_up()
    go, refuse = threading.Event(), {"on": True}
    real = pages._read_back

    def held(write, column, row):
        go.wait(10)
        if refuse["on"]:
            raise RuntimeError("refused for the test")
        return real(write, column, row)

    monkeypatch.setattr(pages, "_read_back", held)
    vid = a_view(org, ids, [{"kind": "entity", "field": "status"}])
    await user.open(f"{URL}/view/{vid}?at={ids['PX']}")

    async def ask(code: str) -> None:
        await user.should_see(marker="ec-cell-T1-0-edit", retries=60)
        user.find(marker="ec-cell-T1-0-edit").click()
        await user.should_see(marker="ec-cell-status", retries=60)
        user.find(marker="ec-cell-status").elements.pop().set_value(code)
        user.find(marker="ec-cell-save").click()
        await user.should_see(marker="ec-cell-T1-0-pending", retries=60)

    def shown() -> str:
        return user.find(marker="ec-cell-T1-0").elements.pop().text

    await ask("done")
    assert shown() == "done"  # asked for, dimmed
    assert user.find(marker="ec-cell-T1-0-color").elements.pop().text_color == "green"
    user.find(marker="ec-cell-T1-0-edit").click()  # takes no click while written
    await user.should_not_see(marker="ec-cell-status")
    go.set()
    await user.should_see("Not saved", retries=60)
    await user.should_not_see(marker="ec-cell-T1-0-pending", retries=60)
    assert shown() == ""  # refused: as it was

    go.clear()
    refuse["on"] = False
    await ask("in_progress")
    go.set()
    await until(lambda: org.queries.run(A, "entities", "get", {"id": ids["T1"]}).status == "in_progress", timeout=10)
    await user.should_not_see(marker="ec-cell-T1-0-pending", retries=60)
    assert shown() == "in_progress"


async def form_field(user: User, kind: type) -> Any:
    """The open cell dialog's form field of that kind (an input, a select)."""
    found: list[Any] = []

    def shown() -> bool:
        try:
            forms = user.find(marker="ec-cell-form").elements
        except AssertionError:
            return False
        found[:] = [e for f in forms for e in f.descendants() if type(e) is kind]
        return len(found) == 1

    await until(shown, timeout=10)
    return found[0]


async def test_empty_collection_cells_of_members_are_editable(user: User, started, org):
    from nicegui import ui

    rt, ids = started
    cid = create(org, ids["PX"], [ids["T1"], ids["T2"]])
    change(org, cid, ids["PX"], {"op": "set_member_attributes", "entity_id": ids["T2"], "values": {"status": "done"}})
    columns = [
        {"kind": "entity", "field": "code"},
        {"kind": "collection", "collection_id": cid, "field": "status"},
        {"kind": "collection", "collection_id": cid, "field": "notes"},
    ]
    vid = a_view(org, ids, columns)
    await user.open(f"{URL}/view/{vid}?at={ids['PX']}")
    await user.should_see("done", retries=60)
    for marker in ("ec-cell-T1-1-edit", "ec-cell-T1-2-edit", "ec-cell-T2-1-edit", "ec-cell-T2-2-edit"):
        await user.should_see(marker=marker)
    user.find(marker="ec-cell-T1-2-edit").click()
    await user.should_see(marker="ec-cell-form", retries=60)  # the type's field, as in the collection
    (await form_field(user, ui.input)).set_value("a note")
    user.find(marker="ec-cell-save").click()
    await user.should_see("a note", retries=60)

    # a choice of the type is a dropdown
    user.find(marker="ec-cell-T2-1-edit").click()
    await user.should_see(marker="ec-cell-form", retries=60)
    status = await form_field(user, ui.select)
    assert set(status.options) >= {"todo", "in_progress", "done", "cancel"} and status.value == "done"
    status.set_value("cancel")
    user.find(marker="ec-cell-save").click()
    await user.should_see("cancel", retries=60)


async def pick_under(user: User, under: str, child: str) -> None:
    """Open the path's ``/`` menu and pick ``child``; again if a redraw (an org event) closed it."""
    for _ in range(10):
        user.find(marker=under).click()
        try:
            await user.should_see(marker=child, retries=10)
        except AssertionError:
            continue
        user.find(marker=child).click()
        return
    raise AssertionError(f"{child} never listed under {under}")


async def test_the_collection_page_walks_its_seen_from_path(user: User, started, org):
    rt, ids = started
    cid = create(org, ids["PX"], [ids["T1"], ids["T2"]])
    await user.open(f"{URL}/collection/{cid}?at={ids['PX']}")
    await user.should_see(marker="ec-member-T1", retries=60)
    await pick_under(user, "ec-seen-from-under-0", "ec-seen-from-child-T2")  # a child of PX
    await user.should_see(marker="ec-seen-from-crumb-1", retries=60)
    assert user.find(marker="ec-seen-from-crumb-1").elements.pop().text == "T2"
    await pick_under(user, "ec-seen-from-under-0", "ec-seen-from-child-T1")  # T2's sibling

    def at_t1() -> bool:
        try:  # find() raises while the new page is not shown yet
            return user.find(marker="ec-seen-from-crumb-1").elements.pop().text == "T1"
        except AssertionError:
            return False

    await until(at_t1, timeout=10)


async def test_a_non_member_cell_offers_to_add_it(user: User, started, org):
    rt, ids = started
    cid = create(org, ids["PX"], [ids["T2"]])
    columns = [{"kind": "entity", "field": "code"}, {"kind": "collection", "collection_id": cid, "field": "status"}]
    vid = a_view(org, ids, columns)
    await user.open(f"{URL}/view/{vid}?at={ids['PX']}")
    await user.should_see(marker="ec-cell-T1-1-edit", retries=60)  # T1: not a member, but addable
    user.find(marker="ec-cell-T1-1-edit").click()
    await user.should_see("The entity PX/T1 is not in the collection Week 50, add it?", retries=60)
    user.find(marker="ec-add-member-yes").click()
    await until(lambda: members(rt, cid, ids["PX"]) == ["T2", "T1"], timeout=10)

    def t1_status() -> str | None:
        try:
            return user.find(marker="ec-cell-T1-1").elements.pop().text
        except AssertionError:
            return None

    await until(lambda: t1_status() == "todo", timeout=10)  # a member now, with the type's default


async def test_descriptions_and_the_view_properties_show_under_the_header(user: User, started, org):
    rt, ids = started
    payload = {"type": "entity_collections.basic", "root_id": ids["PX"], "name": "Casting", "members": []}
    payload["description"] = "Who plays whom"
    cid = org.commands.execute(A, "entity_collections.EntityCollection", "create", payload).aggregate_id
    org.catch_up()
    await user.open(f"{URL}/collection/{cid}?at={ids['PX']}")
    await user.should_see("Who plays whom", retries=60)

    criteria = {
        "types": ["task"],
        "status": "wip",
        "attributes": [{"path": "frames", "op": "gt", "value": 50}],
        "in_collections": [{"collection_id": cid, "member_attributes": [{"path": "status", "value": "todo"}]}],
        "order_by": ["-code"],
    }
    view = {"root_id": ids["PX"], "name": "Busy", "description": "Tasks in progress", "criteria": criteria}
    vid = org.commands.execute(A, "entity_collections.EntityView", "create", view).aggregate_id
    org.catch_up()
    await user.open(f"{URL}/view/{vid}?at={ids['PX']}")
    await user.should_see("Tasks in progress", retries=60)
    for text in ("task", "wip", "frames > 50", "Casting where status = todo", "-code"):
        await user.should_see(text)


async def test_members_show_their_type_icon_and_the_path_code_or_name(user: User, started, org):
    from nicegui import ui

    rt, ids = started
    org.commands.execute(A, "entities.Entity", "rename", {"code": "T2", "name": "Second task"}, ids["T2"])
    org.catch_up()
    cid = create(org, ids["PX"], [ids["T1"], ids["T2"]])
    await user.open(f"{URL}/collection/{cid}?at={ids['PX']}")
    await user.should_see(marker="ec-member-T2-label", retries=60)

    def labels() -> list[str] | None:
        try:
            return [user.find(marker=f"ec-member-{c}-label").elements.pop().text for c in ("T1", "T2")]
        except AssertionError:
            return None

    assert labels() == ["T1", "T2"]  # the code by default
    row = user.find(marker="ec-member-T2").elements.pop()
    assert [i.props["name"] for i in row.descendants() if isinstance(i, ui.icon)][1]  # the type's icon
    toggle = user.find(marker="ec-member-label").elements.pop()
    toggle.set_value("path")
    await until(lambda: labels() == ["PX/T1", "PX/T2"], timeout=10)
    user.find(marker="ec-member-label").elements.pop().set_value("name")
    await until(lambda: labels() == ["T1", "Second task"], timeout=10)  # no name: its code
    from tgzr.edge.nice_apps.entity_collections.app import member_display

    assert member_display.load().label == "name"  # this user's choice, kept


def roots(org, kind: str) -> dict[str, str]:
    """name -> root id of the collections or views created so far."""
    stream = "EntityCollection" if kind == "collection" else "EntityView"
    return {
        e.data["name"]: e.data["root_id"]
        for e in org.store.read(after=0, limit=10_000)
        if e.event_type == f"entity_collections.{stream}.Created"
    }


async def test_the_new_dialogs_bind_where_their_path_is_walked(user: User, started, org):
    rt, ids = started
    await user.open(f"{URL}/collections")
    await user.should_see(marker="ec-new-collection", retries=60)

    user.find(marker="ec-new-collection").click()
    await user.should_see(marker="ec-new-collection-dialog", retries=60)
    await user.should_see(marker="ec-bound-to-crumb-0")  # PX, the context
    user.find(marker="ec-bound-to-under-0").click()  # PX's children
    await user.should_see(marker="ec-bound-to-child-T1", retries=60)
    user.find(marker="ec-bound-to-child-T1").click()
    await user.should_see(marker="ec-bound-to-crumb-1", retries=60)
    user.find(marker="ec-new-name").type("On T1")
    user.find(marker="ec-new-create").click()
    await until(lambda: roots(org, "collection").get("On T1") == ids["T1"], timeout=10)

    await user.open(f"{URL}/views")
    await user.should_see(marker="ec-new-view", retries=60)
    user.find(marker="ec-new-view").click()
    await user.should_see(marker="ec-new-view-dialog", retries=60)
    user.find(marker="ec-bound-to-under-0").click()
    await user.should_see(marker="ec-bound-to-child-T2", retries=60)
    user.find(marker="ec-bound-to-child-T2").click()
    await user.should_see(marker="ec-bound-to-crumb-1", retries=60)
    user.find(marker="ec-view-name").type("On T2")
    user.find(marker="ec-view-create").click()
    await until(lambda: roots(org, "view").get("On T2") == ids["T2"], timeout=10)


async def test_home_opens_the_collections_and_the_views_pages(user: User, started, org):
    rt, ids = started
    create(org, ids["PX"], [ids["T1"]], name="Holds T1")
    await user.open(URL)
    await user.should_see(marker="ec-row-Holds T1", retries=60)
    user.find(marker="ec-home-views").click()  # a column's title
    await until(lambda: user.back_history[-1] == f"{URL}/views", timeout=10)
    await user.should_see(marker="ec-new-view", retries=60)
    await user.should_not_see(marker="ec-new-collection")
    user.navigate.back()
    await user.should_see(marker="ec-home-collections", retries=60)
    user.find(marker="ec-home-collections").click()
    await until(lambda: user.back_history[-1] == f"{URL}/collections", timeout=10)
    await user.should_see(marker="ec-new-collection", retries=60)
    await user.should_see(marker="ec-row-Holds T1", retries=60)
    user.find(marker="ec-row-Holds T1").click()  # a row: its page
    await until(lambda: "/collection/" in user.back_history[-1], timeout=10)


async def test_the_list_filters_are_in_the_url(user: User, started, org):
    rt, ids = started
    create(org, ids["PX"], [ids["T1"]], name="Holds T1")
    create(org, ids["PX"], [ids["T2"]], name="Holds T2")
    await user.open(f"{URL}/collections?below=1&type=entity_collections.basic&holding={ids['T1']}")
    await user.should_see(marker="ec-row-Holds T1", retries=60)
    await user.should_not_see(marker="ec-row-Holds T2")  # the holding filter, from the URL
    assert user.find(marker="ec-subtree").elements.pop().value is True
    assert user.find(marker="ec-type").elements.pop().value == "entity_collections.basic"
    assert [p.label for p in user.find(marker="ec-containing").elements.pop().picked] == ["PX / T1"]

    user.find(marker="ec-subtree").elements.pop().set_value(False)
    expected = f"{URL}/collections?type=entity_collections.basic&holding={ids['T1']}"
    await until(lambda: user.back_history[-1] == expected, timeout=10)
    user.find(marker="ec-containing").elements.pop().set_value(None)  # cleared
    await until(lambda: user.back_history[-1] == f"{URL}/collections?type=entity_collections.basic", timeout=10)
    await user.should_see(marker="ec-row-Holds T2", retries=60)
    user.navigate.back()  # the holding filter again
    await user.should_not_see(marker="ec-row-Holds T2", retries=60)


async def test_members_are_added_from_the_add_dialog(user: User, started, org):
    rt, ids = started
    cid = create(org, ids["PX"], [ids["T1"]])
    await user.open(f"{URL}/collection/{cid}?at={ids['PX']}")
    await user.should_see(marker="ec-add", retries=60)
    await user.should_not_see(marker="ec-add-members")  # in the dialog only
    user.find(marker="ec-add").click()
    await user.should_see(marker="ec-add-dialog", retries=60)
    picker = user.find(marker="ec-add-members").elements.pop()
    await picker.search("T2")
    picker.value = [f"entity:{ids['T2']}"]
    user.find(marker="ec-add-confirm").click()
    await until(lambda: members(rt, cid, ids["PX"]) == ["T1", "T2"], timeout=10)
    await user.should_see(marker="ec-member-T2", retries=60)


async def test_a_level_lists_its_changes_and_goes_there(user: User, started, org):
    rt, ids = started
    cid = create(org, ids["PX"], [ids["T1"]])
    change(org, cid, ids["PX"], {"op": "set_member_attributes", "entity_id": ids["T1"], "values": {"status": "done"}})
    await user.open(f"{URL}/collection/{cid}?at={ids['T1']}")  # levels: PX, then T1 (no change)
    await user.should_see(marker="ec-level-0-changes", retries=60)
    user.find(marker="ec-level-0-changes").click()
    await user.should_see(marker="ec-level-dialog", retries=60)
    await user.should_see("Created with PX / T1")  # the root's history, from the log
    await user.should_see("Set PX / T1: status = done")
    stamps = [
        e.text
        for c in user.find(marker="ec-level-change").elements
        for e in c.descendants()
        if "·" in getattr(e, "text", "")
    ]
    assert len(stamps) == 2 and all(A.actor in t for t in stamps)  # when · who (a service: its id)
    user.find(marker="ec-level-go").click()
    await until(lambda: user.back_history[-1] == f"{URL}/collection/{cid}?at={ids['PX']}", timeout=10)


async def test_the_view_and_the_collection_filter_their_rows(user: User, started, org):
    rt, ids = started
    vid = a_view(org, ids, [{"kind": "entity", "field": "code"}])
    await user.open(f"{URL}/view/{vid}?at={ids['PX']}")
    await user.should_see(marker="ec-cell-T2-0", retries=60)
    user.find(marker="ec-filter").type("t1")  # case-insensitive, in codes, names and cells
    await user.should_not_see(marker="ec-cell-T2-0", retries=60)
    await user.should_see(marker="ec-cell-T1-0")
    await user.should_see("1 of 2 entities")
    user.find(marker="ec-filter").elements.pop().set_value(None)  # cleared
    await user.should_see(marker="ec-cell-T2-0", retries=60)
    await user.should_see("2 entities")

    cid = create(org, ids["PX"], [ids["T1"], ids["T2"]])
    await user.open(f"{URL}/collection/{cid}?at={ids['PX']}")
    await user.should_see(marker="ec-member-T2", retries=60)
    user.find(marker="ec-filter").type("T2")
    await user.should_not_see(marker="ec-member-T1", retries=60)
    await user.should_see(marker="ec-member-T2")
    await user.should_see("1 of 2 members")
    assert user.find(marker="ec-members").elements.pop().props["options"]["disabled"]  # no drag while filtered
    user.find(marker="ec-filter").elements.pop().set_value("")
    await user.should_see(marker="ec-member-T1", retries=60)
    assert not user.find(marker="ec-members").elements.pop().props["options"]["disabled"]


async def test_the_member_menus_show_actions_written_for_an_entity(user: User, started, org):
    """Show in Entity Browser, Browse Files: in a member's menu and a view's row menu."""
    rt, ids = started
    cid = create(org, ids["PX"], [ids["T1"]])
    await user.open(f"{URL}/collection/{cid}?at={ids['PX']}")
    await user.should_see(marker="action-menu-elsewhere.look", retries=60)
    user.find(marker="action-menu-elsewhere.look").click()
    await user.should_see("Looking at T1", retries=60)

    vid = a_view(org, ids, [{"kind": "entity", "field": "code"}])
    await user.open(f"{URL}/view/{vid}?at={ids['PX']}")
    await user.should_see(marker="ec-cell-T1-0", retries=60)
    assert len(user.find(marker="action-menu-elsewhere.look").elements) == 2  # T1's, T2's


async def test_seen_from_on_the_list_pages_follows_the_address(user: User, started, org):
    """Walking "Seen from" goes to the page's address for that entity (?at=); the client's
    context stays; without ?at= the page is seen from the context."""
    rt, ids = started
    create(org, ids["T1"], [ids["T1"]], name="On T1")
    for page in ("", "/collections", "/views"):
        await user.open(f"{URL}{page}")
        await user.should_see(marker="ec-here-crumb-0", retries=60)
        if page != "/views":
            await user.should_not_see(marker="ec-row-On T1")  # bound below PX, the context
        user.find(marker="ec-here-under-0").click()  # PX's children
        await user.should_see(marker="ec-here-child-T1", retries=60)
        user.find(marker="ec-here-child-T1").click()
        await until(lambda page=page: user.back_history[-1] == f"{URL}{page or '/'}?at={ids['T1']}", timeout=10)
        await user.should_see(marker="ec-here-crumb-1", retries=60)
        assert rt.context.entity is not None and rt.context.entity.id == ids["PX"]  # unchanged
        if page != "/views":
            await user.should_see(marker="ec-row-On T1", retries=60)
    await user.open(f"{URL}/collections?at={ids['T1']}")  # New binds to the page's entity
    await user.should_see(marker="ec-new-collection", retries=60)
    user.find(marker="ec-new-collection").click()
    await user.should_see(marker="ec-bound-to-crumb-1", retries=60)
