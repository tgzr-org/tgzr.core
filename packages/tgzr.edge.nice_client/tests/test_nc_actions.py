"""Actions (V3-D58, V3/actions.md): contexts declared by host apps, actions from apps and action
packages, matching, order, results, errors, the per-user switch and Manage's pages."""

from __future__ import annotations

import time
from importlib.metadata import EntryPoint

import pytest
from nicegui import ui
from nicegui.testing import User
from pydantic import BaseModel
from tgzr.edge.nice_client.actions import (
    ActionBar,
    ActionCtx,
    ActionMenu,
    ActionPackage,
    ActionResult,
    ActionSlot,
    action,
    run_action,
)
from tgzr.edge.nice_client.app_manager import NiceAppManager
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.plugins import LoadedPlugin, PluginReport

SHOT = EntityRef("e1", "shot", "SH010", "PX / SH010")
ASSET = EntityRef("e2", "asset", "CHAR", "PX / CHAR")


class RenderForm(BaseModel):
    frames: str = "1-10"


def build_host() -> NiceApp:
    host = NiceApp("host", client_api=">=4,<5")
    host.action_context("bar", kind="toolbar", item=EntityRef, selection="many", title="Bar")
    host.action_context("menu", kind="menu", item=EntityRef)
    host.action_context("slot", kind="widget", item=EntityRef)
    return host


def build_package(calls: list) -> ActionPackage:
    @action(
        "render",
        title="Render",
        icon="movie",
        tooltip="Submit a render",
        contexts=["host.*"],
        item=EntityRef,
        entity_types=("shot",),
    )
    async def render(ctx: ActionCtx) -> ActionResult | None:
        values = await ctx.ask(RenderForm, title="Render")
        if values is None:
            return None
        calls.append((ctx.item.code, values.frames, ctx.context.full_name))
        return ActionResult.notify(f"rendering {values.frames}")

    @action("publish", title="Publish", contexts="host.bar", group="b", order=200, enabled=lambda c: "not reviewed")
    def publish(ctx: ActionCtx) -> None:
        calls.append("publish")

    @action("tasks_only", title="Tasks", contexts="host.bar", modules=["tasks>=1"])
    def tasks_only(ctx: ActionCtx) -> None:
        pass

    @action("selected", title="Selected", contexts="host.bar", selection="many")
    def selected(ctx: ActionCtx) -> ActionResult:
        calls.append([s.code for s in ctx.selection])
        return ActionResult.refresh_actions()

    @action("badge", title="Badge", contexts="host.slot", widget=True)
    def badge(ctx: ActionCtx) -> None:
        ui.label(f"badge for {ctx.item.code}").mark("badge-label")

    return ActionPackage("studio", actions=[render, publish, tasks_only, selected, badge])


@pytest.fixture
def setup():
    calls: list = []
    host = build_host()
    contributor = NiceApp("contrib", client_api=">=4,<5")

    @contributor.action("first", title="First", contexts=["host.bar"], group="b", order=200)
    def first(ctx: ActionCtx) -> ActionResult:
        return ActionResult.navigate("/apps/host/elsewhere")

    @contributor.action("boom", title="Boom", contexts=["host.bar"], when=lambda c: 1 / 0)
    def boom(ctx: ActionCtx) -> None:
        pass

    @contributor.action("crash", title="Crash", contexts=["host.bar"], group="z")
    def crash(ctx: ActionCtx) -> None:
        raise RuntimeError("kaput")

    @contributor.action("typo", title="Typo", contexts=["nowhere.*"])
    def typo(ctx: ActionCtx) -> None:
        pass

    report = PluginReport(loaded=[LoadedPlugin(a, "test", "test", "0") for a in (host, contributor)])
    manager = NiceAppManager(report, action_packages=[build_package(calls)])
    rt = manager.setup(org_url="https://org.test")
    return manager, rt, calls


def test_contexts_and_actions_are_registered(setup):
    manager, _rt, _ = setup
    reg = manager.actions
    assert set(reg.contexts()) >= {"host.bar", "host.menu", "host.slot", "manage.context"}
    ids = {a.full_id for a in reg.actions()}
    assert {"studio.render", "contrib.first"} <= ids and "manage.open_in_blender" not in ids  # Native Apps' now
    assert reg.targets(reg.get("contrib.typo")) == []  # reported on Manage: no installed context
    assert reg.targets(reg.get("studio.render")) == ["host.bar", "host.menu", "host.slot"]


def test_order_groups_and_static_rules(setup):
    manager, _rt, _ = setup
    reg = manager.actions
    names = [a.full_id for a in reg.candidates(reg.context("host.bar"))]
    # by group, then higher order first, then id; widget actions stay out of a toolbar
    assert names.index("contrib.first") < names.index("studio.publish") < names.index("contrib.crash")
    assert "studio.badge" not in names
    assert [a.full_id for a in reg.candidates(reg.context("host.slot"))] == ["studio.badge"]


async def test_dynamic_rules_item_types_selection_and_modules(setup):
    manager, rt, _ = setup
    reg = manager.actions
    bar = reg.context("host.bar")

    def shown(item, selection=()):
        return {a.full_id for a in reg.candidates(bar) if reg.applies(a, ActionCtx(None, bar, item, selection))}

    assert "studio.render" in shown(SHOT) and "studio.render" not in shown(ASSET)  # entity_types
    assert "studio.selected" not in shown(SHOT) and "studio.selected" in shown(SHOT, [SHOT, ASSET])
    assert "studio.tasks_only" not in shown(SHOT)  # the org's modules are not known yet
    rt._org_modules = (time.monotonic(), {"tasks": "1.2"})
    assert "studio.tasks_only" in shown(SHOT)
    rt._org_modules = (time.monotonic(), {"tasks": "0.9"})
    assert "studio.tasks_only" not in shown(SHOT)
    assert (
        "contrib.boom" not in shown(SHOT) and manager.actions.stats["contrib.boom"].errors >= 1
    )  # when raised (counted at each evaluation)


async def test_run_asks_and_returns_its_result(setup):
    manager, _rt, calls = setup
    res = await run_action(
        manager, "studio.render", context="host.bar", item=SHOT, answers={RenderForm: RenderForm(frames="5-9")}
    )
    assert res == ActionResult.notify("rendering 5-9") and calls == [("SH010", "5-9", "host.bar")]
    assert await run_action(manager, "studio.render", context="host.bar", item=SHOT, answers={RenderForm: None}) is None
    assert await run_action(manager, "contrib.crash", context="host.bar", item=SHOT) is None
    stat = manager.actions.stats["contrib.crash"]
    assert stat.errors == 1 and "kaput" in stat.last_error


def _host_page(manager, item=SHOT, selection=()):
    @ui.page("/")
    def page() -> None:
        ActionBar("host.bar", item=item, selection=selection).mark("the-bar")
        with ui.button("menu").mark("menu-button"):
            ActionMenu("host.menu", item=item)
        ActionSlot("host.slot", item=item)
        ui.label("page still here").mark("alive")


async def test_the_bar_renders_greys_out_and_survives_errors(user: User, setup):
    manager, _rt, calls = setup
    _host_page(manager)
    await user.open("/")
    await user.should_see(marker="alive")  # a raising `when` did not break the page
    await user.should_see(marker="action-studio.render")
    await user.should_see(marker="action-contrib.first")
    publish = user.find(marker="action-studio.publish").elements.pop()
    assert not publish.enabled  # greyed out with its reason
    await user.should_see("badge for SH010")  # the widget kind renders itself
    user.find(marker="action-contrib.crash").click()
    await user.should_see("Crash failed: kaput")
    await user.should_see(marker="alive")


async def test_a_menu_item_s_tooltip_is_on_its_icon_only(user: User, setup):
    """Over the whole item, a tooltip covers the items below it."""
    manager, _rt, _ = setup
    _host_page(manager)
    await user.open("/")
    await user.should_see(marker="action-menu-studio.render")
    [item] = user.find(marker="action-menu-studio.render").elements
    [icon] = [e for e in item.descendants() if isinstance(e, ui.icon)]
    tips = {e.props.get("target"): e.text for e in item.descendants() if isinstance(e, ui.tooltip)}
    assert tips == {f"#{icon.html_id}": "Submit a render"}


async def test_switching_an_action_off_hides_it_and_manage_lists_actions(user: User, setup):
    manager, _rt, _ = setup
    _host_page(manager)

    @ui.page("/manage-actions")
    def manage_actions() -> None:
        manager.get_app("manage").pages["/actions"].handler()

    await user.open("/manage-actions")
    await user.should_see(marker="actions-row-studio.render")
    await user.should_see("no installed context", marker="actions-where-contrib.typo")
    user.find(marker="actions-switch-studio.render").elements.pop().set_value(False)
    doc = manager.get_app("manage").documents["actions"]
    assert doc.load().disabled == ["studio.render"]
    assert "studio.render" not in {a.full_id for a in manager.actions.candidates(manager.actions.context("host.bar"))}
    await user.open("/")
    await user.should_see(marker="action-contrib.first")
    await user.should_not_see(marker="action-studio.render")


async def test_manage_filters_the_actions_by_app_and_by_context(user: User, setup):
    manager, _rt, _ = setup

    @ui.page("/manage-actions")
    def manage_actions() -> None:
        manager.get_app("manage").pages["/actions"].handler()

    await user.open("/manage-actions")
    [by_app] = user.find(marker="actions-filter-app").elements
    [by_context] = user.find(marker="actions-filter-context").elements

    def shown() -> set[str]:
        [found] = user.find(marker="actions-list").elements
        marks = [m for e in found.descendants() for m in e._markers]
        return {m.removeprefix("actions-row-") for m in marks if m.startswith("actions-row-")}

    def groups() -> list[tuple[str, set[str]]]:
        """Each app's heading, with the actions under it."""
        [found] = user.find(marker="actions-list").elements
        marks = [m for e in found for m in e._markers]
        under: list[tuple[str, set[str]]] = []
        for mark in marks:
            if mark.startswith("actions-group-"):
                under.append((mark.removeprefix("actions-group-"), set()))
            elif mark.startswith("actions-row-"):
                under[-1][1].add(mark.removeprefix("actions-row-"))
        return under

    everything = {a.full_id for a in manager.actions.actions()}
    assert shown() == everything
    names = {i.split(".")[0] for i in everything}
    assert len(groups()) == len(names)
    assert dict(groups()) == {n: {i for i in everything if i.split(".")[0] == n} for n in names}
    assert (
        set(by_app.options) == {i.split(".")[0] for i in everything} and by_context.options["host.slot"] == "host.slot"
    )
    by_app.set_value(["studio"])
    await user.should_see(f"of {len(everything)} actions")
    assert shown() == {i for i in everything if i.startswith("studio.")}
    by_context.set_value(["host.slot"])  # both
    await user.should_see(f"2 of {len(everything)} actions")
    assert shown() == {"studio.render", "studio.badge"} and [name for name, _ in groups()] == ["studio"]
    user.find(marker="actions-switch-studio.badge").elements.pop().set_value(False)
    by_app.set_value([])  # the context alone; the switch stays as it was put
    await user.should_see(marker="actions-row-studio.badge")
    assert shown() == {i for i in everything if "host.slot" in manager.actions.targets(manager.actions.get(i))}
    assert not user.find(marker="actions-switch-studio.badge").elements.pop().value
    by_context.set_value(["host.slot", "host.bar"])  # in either
    in_either = {
        i for i in everything if {"host.slot", "host.bar"} & set(manager.actions.targets(manager.actions.get(i)))
    }
    await user.should_see(f"{len(in_either)} of {len(everything)} actions")
    assert shown() == in_either
    by_context.set_value([])  # cleared
    await user.should_see(marker="actions-row-contrib.typo")
    assert shown() == everything
    by_app.set_value(["studio", "contrib"])
    await user.should_see(f"of {len(everything)} actions")
    assert shown() == {i for i in everything if i.split(".")[0] in ("studio", "contrib")}


def test_action_packages_from_entry_points_and_refusals():
    manager = NiceAppManager(PluginReport())
    eps = [
        EntryPoint("good", "nc_action_pkgs:good", "tgzr.edge.actions"),
        EntryPoint("future", "nc_action_pkgs:future", "tgzr.edge.actions"),
        EntryPoint("wrong", "nc_action_pkgs:not_a_package", "tgzr.edge.actions"),
        EntryPoint("missing", "nc_no_such_module:x", "tgzr.edge.actions"),
    ]
    manager.actions.load_packages(eps)
    assert list(manager.actions.packages) == ["good"]
    refused = manager.actions.refused_packages
    assert "this client provides 4.0" in refused["future"]
    assert "not an ActionPackage" in refused["wrong"] and refused["missing"].startswith("import failed")


async def test_ask_shows_a_dialog_and_the_result_is_told(user: User, setup):
    manager, _rt, calls = setup
    _host_page(manager)
    await user.open("/")
    user.find(marker="action-studio.render").click()
    await user.should_see("Frames", retries=60)  # the RenderForm dialog (PydanticDialog)
    user.find("OK").click()
    await user.should_see("rendering 1-10", retries=60)
    assert calls == [("SH010", "1-10", "host.bar")]


# -- widgets offered for items (client API 3.3) ------------------------------------------------


class TileOptions(BaseModel):
    entity: str = ""


def test_a_widget_is_offered_for_an_item_in_its_contexts():
    app = NiceApp("tiles", client_api=">=4,<5")
    app.action_context("rows", kind="menu", item=EntityRef)

    @app.widget(
        "entity",
        options=TileOptions,
        item=EntityRef,
        offered_in=["tiles.rows", "other.*"],
        options_for=lambda ref: TileOptions(entity=ref.id),
    )
    def tile(options: TileOptions) -> None: ...

    @app.widget("plain")
    def plain() -> None: ...

    manager = NiceAppManager(PluginReport(loaded=[LoadedPlugin(app, "test", "test", "0")]))
    manager.setup(org_url="https://org.test")
    ref = EntityRef(id="e1")
    [(wid, info)] = manager.widget_offers("tiles.rows", ref)
    assert wid == "widget:tiles:entity" and info.options_of(ref) == {"entity": "e1"}
    assert [w for w, _ in manager.widget_offers("other.menu", ref)] == ["widget:tiles:entity"]  # a pattern
    assert manager.widget_offers("tiles.elsewhere", ref) == []  # not offered there
    assert manager.widget_offers("tiles.rows", "not an entity") == []  # not that item type


def test_an_offered_widget_declares_all_its_parts():
    app = NiceApp("tiles2", client_api=">=4,<5")
    with pytest.raises(ValueError, match="together"):
        app.widget("a", options=TileOptions, item=EntityRef, offered_in=["x.y"])
    with pytest.raises(ValueError, match="options model"):
        app.widget("b", item=EntityRef, offered_in=["x.y"], options_for=lambda ref: TileOptions())


async def test_a_menu_shows_another_context_s_actions_after_its_own(user: User, setup):
    """``also``: a member's menu, then its entity's (an action written for an entity)."""
    manager, _rt, _ = setup

    @ui.page("/")
    def page() -> None:
        with ui.button("menu").mark("menu-button"):
            ActionMenu("host.menu", item=ASSET, also=[("host.bar", SHOT)])

    await user.open("/")
    await user.should_see(marker="action-menu-contrib.first")  # host.bar's only
    await user.should_see(marker="action-menu-studio.render")  # the shot, through host.bar
    await user.should_not_see(marker="actions-none")


async def test_many_menus_read_the_org_s_modules_once(user: User, setup):
    """A page of rows, each with its menu: one read, then every menu shows the action."""
    manager, rt, _ = setup
    reads: list[int] = []

    def read_org_modules() -> dict[str, str]:
        reads.append(1)
        rt._org_modules = (time.monotonic(), {"tasks": "1.2"})
        return {"tasks": "1.2"}

    rt.read_org_modules = read_org_modules  # type: ignore[method-assign]

    @ui.page("/")
    def page() -> None:
        for n in range(5):
            with ui.button(f"menu {n}"):
                ActionMenu("host.menu", item=ASSET, also=[("host.bar", SHOT)])

    await user.open("/")
    await user.should_see(marker="action-menu-studio.tasks_only", retries=60)
    assert len(user.find(marker="action-menu-studio.tasks_only").elements) == 5
    assert len(reads) == 1
