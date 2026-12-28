"""The Settings app in the client's shell (NiceGUI's user simulation), against a live org
seeded with project PX and its tasks T1 and T2, and a test module declaring a key."""

from __future__ import annotations

from importlib.metadata import entry_points
from typing import Literal

import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.naming.server
import tgzr.orgs.modules.native_apps.server
import tgzr.orgs.modules.status.server
from nc_helpers import FakeAgent, client_runtime, until, wait_until
from nc_live import *  # noqa: F403 - the live org fixtures
from nicegui import ui
from nicegui.testing import User
from pydantic import BaseModel
from tgzr.edge.nice_apps.settings_editor import SettingsEditorPlugin
from tgzr.edge.nice_apps.settings_editor.app import app
from tgzr.edge.nice_client.actions import ActionCtx, ActionResult, run_action
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP
from tgzr.edge.nice_client.ui import build_ui, prepare
from tgzr.orgs.contract import SettingsKeyRef
from tgzr.orgs.contract.builtins.settings import SettingsKeyAt
from tgzr.orgs.org.auth import system_principal
from tgzr.orgs.org.modules import Module
from tgzr.orgs.org.modules.api import SettingsKey

URL = "/apps/settings_editor"
A = system_principal("test")


class ShotSettings(BaseModel):
    fps: float = 24.0
    color_space: Literal["ACEScg", "sRGB"] = "ACEScg"


shot_key = SettingsKeyRef[ShotSettings]("acme.shot")
bank_key = SettingsKeyRef[ShotSettings]("acme.bank")
acme = Module(
    namespace="acme",
    version="1.0.0",
    publisher="platform",
    settings=[SettingsKey(shot_key, title="Shot"), SettingsKey(bank_key, title="Bank", levels="org")],
)


@pytest.fixture
def first_party_modules():
    return [
        tgzr.orgs.modules.directory.server.module,
        tgzr.orgs.modules.naming.server.module,
        tgzr.orgs.modules.native_apps.server.module,
        tgzr.orgs.modules.status.server.module,
        acme,
    ]


def test_the_entry_point_is_declared():
    [ep] = [e for e in entry_points(group=ENTRY_POINT_GROUP) if e.name == "settings_editor"]
    assert ep.load() is SettingsEditorPlugin
    assert SettingsEditorPlugin().get_app() is app
    assert list(app.pages) == ["/"]
    assert sorted(app.action_contexts) == ["compare_toolbar", "key_toolbar"]
    assert app.action_contexts["key_toolbar"].item is SettingsKeyAt


# Another app's action for one key, in the key toolbar (V3-D74)
elsewhere = NiceApp("elsewhere", client_api=">=4,<5")


@elsewhere.action(
    "fps_tool",
    title="FPS tool",
    contexts=["settings_editor.key_toolbar"],
    item=SettingsKeyAt,
    when=lambda ctx: ctx.item.key == "acme.shot",
    enabled=lambda ctx: "Save first" if ctx.item.has_changes else True,
)
def fps_tool(ctx: ActionCtx) -> ActionResult:
    return ActionResult.notify(f"fps tool at {ctx.item.at.code if ctx.item.at else 'org'}")


def runtime(url: str, token: str):
    rt = client_runtime(url, token, plugins=[app, elsewhere], agent=FakeAgent())
    prepare(rt)
    build_ui(rt)
    assert rt.session is not None and rt.session.signed_in()
    wait_until(lambda: rt.document_push is not None and rt.document_push.connected)  # the org events
    return rt


@pytest.fixture
def started(nc_live, issuer):
    """alice's client (an org admin) and the org's entities (code -> id)."""
    url, ids = nc_live
    rt = runtime(url, issuer.token(sub="alice"))
    yield rt, ids
    if rt.document_push is not None:
        rt.document_push.stop()
    if rt.document_sync is not None:
        rt.document_sync.cancel()


def set_values(org, entity_id, values, key="acme.shot"):
    org.commands.execute(A, "settings.Value", "set", {"entity_id": entity_id, "key": key, "values": values})
    org.catch_up()


def effective(org, entity_id, key="acme.shot"):
    return org.queries.run(A, "settings", "effective", {"entity_id": entity_id, "key": key})


def level_values(org, entity_id, key="acme.shot"):
    levels = org.queries.run(A, "settings", "levels", {"entity_id": entity_id, "key": key})
    return levels[-1].values


def tree_nodes(user: User) -> dict[str, dict]:
    [tree] = user.find(marker="se-tree").elements
    out: dict[str, dict] = {}

    def walk(nodes):
        for n in nodes:
            out[n["id"]] = n
            walk(n.get("children", []))

    walk(tree.props["nodes"])
    return out


def text_of(user: User, marker: str) -> str:
    [el] = user.find(marker=marker).elements
    return getattr(el, "text", "")


async def test_a_value_set_here_with_its_origin_and_the_tree_marks(user: User, started, org):
    rt, ids = started
    set_values(org, None, {"fps": 25})
    set_values(org, ids["PX"], {"color_space": "sRGB"})
    await user.open(f"{URL}/?entity={ids['T1']}&key=acme.shot")
    await user.should_see(marker="se-field-fps", retries=60)
    assert text_of(user, "se-origin-fps") == "from the organization"
    assert text_of(user, "se-origin-color_space") == "from PX"
    assert text_of(user, "se-value-fps") == "25.0"
    nodes = tree_nodes(user)
    assert nodes["org:self"]["here"] == 1 and nodes[ids["PX"]]["here"] == 1 and nodes[ids["T1"]]["here"] == 0
    assert nodes["org:self"]["below"]  # PX sets a field
    # the key toolbar holds the other app's action for this key
    await user.should_see("FPS tool")

    # the origin chip unfolds the field's cascade: the org root's value wins
    user.find(marker="se-origin-fps").click()
    await user.should_see(marker="se-cascade-fps-0", retries=20)

    # Set here: staged, then saved with a message
    user.find(marker="se-set-fps").click()
    await user.should_see(marker="se-edit-fps", retries=20)
    [form] = user.find(marker="se-edit-fps").elements
    form.field_uis["fps"].set_value(30)
    await user.should_see(marker="se-staged")
    user.find(marker="se-save").click()
    await user.should_see(marker="se-save-dialog", retries=20)
    await user.should_see(marker="se-diff-fps")
    user.find(marker="se-save-message").type("for the client")
    user.find(marker="se-save-send").click()
    await until(lambda: effective(org, ids["T1"]).values["fps"] == 30, timeout=10)
    await user.should_see(marker="se-reset-fps", retries=60)
    assert tree_nodes(user)[ids["T1"]]["here"] == 1  # the marks' query waited for the save (read your writes)

    # Reset to inherited
    user.find(marker="se-reset-fps").click()
    await user.should_see(marker="se-undo-fps", retries=20)
    user.find(marker="se-save").click()
    await user.should_see(marker="se-save-dialog", retries=20)
    user.find(marker="se-save-send").click()
    await until(lambda: level_values(org, ids["T1"]) == {}, timeout=10)


async def test_the_cascade_and_compare_views(user: User, started, org):
    rt, ids = started
    set_values(org, None, {"fps": 25})
    set_values(org, ids["PX"], {"fps": 50})
    set_values(org, ids["T2"], {"color_space": "sRGB"})
    await user.open(f"{URL}/?entity={ids['T2']}&key=acme.shot&view=cascade")
    await user.should_see(marker="se-cascade", retries=60)
    [table] = user.find(marker="se-cascade").elements
    fps = next(r for r in table.rows if r["id"] == "fps")
    # columns: default, the organization, PX, T2
    assert (fps["l0"], fps["l1"], fps["l2"]) == ("25.0", "50.0", "")
    assert fps["_win"] == "l1" and fps["_struck"] == ["default", "l0"]

    await user.open(f"{URL}/?entity={ids['PX']}&key=acme.shot&view=compare")
    await user.should_see(marker="se-compare", retries=60)
    [table] = user.find(marker="se-compare").elements
    rows = {r["code"]: r for r in table.rows}
    assert rows["T1"]["fps"] == "50.0" and rows["T1"]["_set"] == []
    assert rows["T2"]["_set"] == ["color_space"] and rows["T2"]["color_space"] == "sRGB"


async def test_a_member_without_write_access_reads_only(user: User, nc_live, issuer, org):
    url, ids = nc_live
    set_values(org, ids["PX"], {"fps": 30})
    rt = runtime(url, issuer.token(sub="bob"))  # a member with no role on PX
    try:
        await user.open(f"{URL}/?key=acme.shot")  # the org root: bob may read, not write
        await user.should_see(marker="se-readonly", retries=60)
        await user.should_not_see(marker="se-set-fps")
    finally:
        if rt.document_push is not None:
            rt.document_push.stop()
        if rt.document_sync is not None:
            rt.document_sync.cancel()


async def test_naming_uses_its_hints_and_is_top_level_only(user: User, started, org):
    rt, ids = started
    await user.open(f"{URL}/?entity={ids['PX']}&key=naming.scheme")
    await user.should_see(marker="se-field-scheme", retries=60)
    user.find(marker="se-set-scheme").click()
    await user.should_see(marker="se-edit-scheme", retries=20)
    [select] = user.find(marker="se-edit-scheme").elements
    assert isinstance(select, ui.select) and "default" in select.options
    # below the top level: read only, with a way to the top-level entity
    await user.open(f"{URL}/?entity={ids['T1']}&key=naming.scheme")
    await user.should_see(marker="se-goto-top", retries=60)


async def test_a_key_of_the_whole_org_is_set_on_the_organization(user: User, started):
    _rt, ids = started
    await user.open(f"{URL}/?entity={ids['PX']}&key=acme.bank")
    await user.should_see(marker="se-goto-org", retries=60)
    await user.should_see("Bank is set on the organization only")
    nodes = tree_nodes(user)
    assert nodes[ids["PX"]]["dim"] and not nodes["org:self"].get("dim")
    user.find(marker="se-goto-org").click()
    await user.should_see(marker="se-set-fps", retries=60)
    await user.should_not_see(marker="se-readonly")


async def test_edit_settings_opens_the_page_on_the_entity(user: User, started):
    rt, ids = started
    ref = EntityRef(ids["T1"], "task", "T1", "PX/T1")
    result = await run_action(rt.apps, "settings_editor.edit", context="manage.entity_path", item=ref)
    assert result is not None and result.navigate_to == f"{URL}/?entity={ids['T1']}"


async def test_cascading_fields_are_edited_with_their_own_widgets(user: User, started, org):
    """native_apps.settings: a map entry with one field set here, and an environment operation."""
    rt, ids = started
    key = "native_apps.settings"
    set_values(org, None, {"apps": {"krita": {"version": "5.2"}}}, key=key)
    await user.open(f"{URL}/?entity={ids['PX']}&key={key}")
    await user.should_see(marker="se-entry-apps-krita", retries=60)  # inherited, with its origin
    # a new entry, its version set here (its other fields stay inherited)
    user.find(marker="se-set-apps").click()
    await user.should_see(marker="se-edit-apps-inherited-krita", retries=20)
    user.find(marker="se-edit-apps-new").type("blender")
    user.find(marker="se-edit-apps-add").click()
    await user.should_see(marker="se-edit-apps-entry-blender", retries=20)
    [box] = user.find(marker="se-edit-apps-entry-blender-version-set").elements
    box.set_value(True)
    [form] = user.find(marker="se-edit-apps-entry-blender-version").elements
    form.field_uis["version"].set_value("5.3")
    # an environment operation
    user.find(marker="se-set-env").click()
    await user.should_see(marker="se-edit-env-add", retries=20)
    user.find(marker="se-edit-env-add").click()
    await user.should_see(marker="se-edit-env-0", retries=20)
    for field, value in (("op", "set"), ("name", "STUDIO"), ("value", "acme")):
        [f] = user.find(marker=f"se-edit-env-0-{field}").elements
        f.field_uis[field].set_value(value)
    user.find(marker="se-save").click()
    await user.should_see(marker="se-save-dialog", retries=20)
    user.find(marker="se-save-send").click()
    await until(
        lambda: (
            level_values(org, ids["PX"], key=key)
            == {"apps": {"blender": {"version": "5.3"}}, "env": [{"op": "set", "name": "STUDIO", "value": "acme"}]}
        ),
        timeout=10,
    )
    e = effective(org, ids["PX"], key=key)
    assert {k: s.label for k, s in e.entry_sources["apps"].items()} == {"krita": "the organization", "blender": "PX"}


async def test_a_map_names_its_entries_and_values_from_queries(user: User, started, org):
    """status.scheme: the entity type from entities.types (x-tgzr-key-choices), the scheme
    from status.schemes (x-tgzr-choices on the entries)."""
    rt, ids = started
    key = "status.scheme"
    await user.open(f"{URL}/?entity={ids['PX']}&key={key}")
    await user.should_see(marker="se-field-by_type", retries=60)
    user.find(marker="se-set-by_type").click()
    await user.should_see(marker="se-edit-by_type-new", retries=20)
    [new] = user.find(marker="se-edit-by_type-new").elements
    assert isinstance(new, ui.select) and {"project", "task"} <= set(new.options)
    new.set_value("task")
    user.find(marker="se-edit-by_type-add").click()
    await user.should_see(marker="se-edit-by_type-entry-task", retries=20)
    [value] = user.find(marker="se-edit-by_type-entry-task-value").elements
    assert isinstance(value, ui.select) and set(value.options) == {"basic", "production"}
    value.set_value("production")
    [new] = user.find(marker="se-edit-by_type-new").elements
    assert "task" not in new.options  # set at this level now
    user.find(marker="se-save").click()
    await user.should_see(marker="se-save-dialog", retries=20)
    user.find(marker="se-save-send").click()
    await until(lambda: level_values(org, ids["PX"], key=key) == {"by_type": {"task": "production"}}, timeout=10)
