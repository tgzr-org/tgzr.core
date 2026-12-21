"""The demo data app in the client's shell (NiceGUI's user simulation), against a live org:
the types page, Create Project, Create Episodes and Create Shots under the current entity."""

from __future__ import annotations

from importlib.metadata import entry_points

import pytest
from nc_helpers import FakeAgent, client_runtime, until, wait_until
from nc_live import *  # noqa: F403 - the live org fixtures
from nicegui.testing import User
from tgzr.edge.nice_apps.demo_data import DemoDataPlugin, plan
from tgzr.edge.nice_apps.demo_data.app import app
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP
from tgzr.edge.nice_client.ui import build_ui, prepare
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.org.auth import system_principal

URL = "/apps/demo_data"
A = system_principal("test")


def test_the_entry_point_is_declared():
    [ep] = [e for e in entry_points(group=ENTRY_POINT_GROUP) if e.name == "demo_data"]
    assert ep.load() is DemoDataPlugin
    assert DemoDataPlugin().get_app() is app
    assert list(app.pages) == ["/", "/types"]
    assert [h.stream_types for h in app.org_event_handlers] == [("entities.EntityType",)]


@pytest.fixture
def started(nc_live, org, issuer):
    """alice's client (an org admin), the org's entities (code -> id); the minimal types."""
    url, ids = nc_live
    rt = client_runtime(url, issuer.token(sub="alice"), plugins=[app], agent=FakeAgent())
    prepare(rt)
    build_ui(rt)
    assert rt.session is not None and rt.session.signed_in()
    wait_until(lambda: rt.document_push is not None and rt.document_push.connected)  # the org events
    yield rt, ids
    if rt.document_push is not None:
        rt.document_push.stop()
    if rt.document_sync is not None:
        rt.document_sync.cancel()


def define_episodic(org) -> None:
    rows = org.queries.run(A, "entities", "types", {})
    for spec in plan.missing_types(rows):
        org.commands.execute(A, "entities.EntityType", "define", spec)
    for type_id, update in plan.extended_types(rows):
        org.commands.execute(A, "entities.EntityType", "update", update, aggregate_id=type_id)
    org.catch_up()


def codes(rt, parent_id: str | None, kind: str) -> list[str]:
    return sorted(r.code for r in rt.session.query(entities.children, {"parent_id": parent_id, "type": kind}))


def child(rt, parent_id: str | None, kind: str, code: str) -> str:
    [found] = [
        r.id for r in rt.session.query(entities.children, {"parent_id": parent_id, "type": kind}) if r.code == code
    ]
    return found


def set_number(user: User, marker: str, value: int) -> None:
    user.find(marker=marker).elements.pop().set_value(value)


async def test_the_types_page_creates_the_episodic_types(user: User, started):
    rt, _ids = started
    await user.open(f"{URL}/types")
    await user.should_see(marker="dd-define-types", retries=60)
    await user.should_see("not defined")
    await user.should_see("not allowed under shot, asset (allowed under: project)")  # the minimal task
    await user.should_see(marker="dd-parents-added")
    user.find(marker="dd-define-types").click()
    await until(lambda: not plan.type_problems(rt.session.query(entities.entity_types)), timeout=10)
    [task] = [r for r in rt.session.query(entities.entity_types) if r.name == "task"]
    assert task.allowed_parents == ["project", "shot", "asset"]
    await user.should_not_see("not defined", retries=60)
    await user.should_see(marker="dd-define-types", retries=60)
    assert not user.find(marker="dd-define-types").elements.pop().enabled


async def test_missing_types_are_named_with_a_link(user: User, started):
    await user.open(URL)
    await user.should_see(marker="dd-missing-types", retries=60)
    await user.should_see("episode: not defined")
    await user.should_see(marker="dd-types-link")
    for button in ("project", "episodes", "shots", "assets"):  # each needs a missing type
        assert not user.find(marker=f"dd-create-{button}").elements.pop().enabled


async def test_create_a_project_with_episodes_and_shots(user: User, started, org):
    rt, _ids = started
    define_episodic(org)
    await user.open(URL)
    await user.should_see(marker="dd-create-project", retries=60)
    await user.should_not_see(marker="dd-missing-types")
    user.find(marker="dd-create-project").click()
    await user.should_see(marker="dd-project-dialog", retries=60)
    user.find(marker="dd-project-code").type("DEMO")
    user.find(marker="dd-project-name").type("Demo project")
    set_number(user, "dd-project-episodes", 2)
    set_number(user, "dd-project-shots", 3)
    user.find(marker="dd-project-create").click()
    await user.should_see("Created 1 project, 2 episodes, 6 shots, 18 tasks", retries=100)
    await until(lambda: codes(rt, None, "project") == ["DEMO", "PX"], timeout=10)
    project = child(rt, None, "project", "DEMO")
    await until(lambda: codes(rt, project, "episode") == ["EP01", "EP02"], timeout=10)
    shots = ["SH010", "SH020", "SH030"]
    for episode in ("EP01", "EP02"):
        await until(lambda e=episode: codes(rt, child(rt, project, "episode", e), "shot") == shots, timeout=10)


async def test_episodes_and_shots_continue_under_the_current_entity(user: User, started, org):
    rt, ids = started
    define_episodic(org)
    rt.context.set(EntityRef(ids["PX"], "project", "PX", "PX"))
    await user.open(URL)
    await user.should_see(marker="dd-context", retries=60)

    user.find(marker="dd-create-episodes").click()
    await user.should_see(marker="dd-episode-dialog", retries=60)
    set_number(user, "dd-count", 2)
    set_number(user, "dd-shots", 1)
    await user.should_see("Create 2 episodes, 2 shots, 6 tasks (EP01 to EP02) under PX?", retries=60)
    user.find(marker="dd-children-create").click()
    await user.should_see("Created 2 episodes, 2 shots, 6 tasks under PX", retries=100)
    await until(lambda: codes(rt, ids["PX"], "episode") == ["EP01", "EP02"], timeout=10)

    episode = child(rt, ids["PX"], "episode", "EP02")
    rt.context.set(EntityRef(episode, "episode", "EP02", "PX / EP02"))
    await user.should_see("Current entity: episode PX / EP02", retries=60)
    user.find(marker="dd-create-shots").click()
    await user.should_see(marker="dd-shot-dialog", retries=60)
    set_number(user, "dd-count", 2)
    await user.should_see("Create 2 shots, 6 tasks (SH020 to SH030) under PX / EP02?", retries=60)
    user.find(marker="dd-children-create").click()
    await user.should_see("Created 2 shots, 6 tasks under PX / EP02", retries=100)
    await until(lambda: codes(rt, episode, "shot") == ["SH010", "SH020", "SH030"], timeout=10)
    shot = child(rt, episode, "shot", "SH030")
    await until(lambda: codes(rt, shot, "task") == ["anim", "comp", "render"], timeout=10)


async def test_a_parent_the_type_does_not_accept_is_told(user: User, started, org):
    rt, ids = started
    define_episodic(org)
    rt.context.set(EntityRef(ids["T1"], "task", "T1", "PX / T1"))
    await user.open(URL)
    await user.should_see(marker="dd-context", retries=60)
    user.find(marker="dd-create-shots").click()
    await user.should_see(marker="dd-not-allowed", retries=60)
    await user.should_see("A shot cannot be created under a task (allowed under: episode).")
    assert not user.find(marker="dd-children-create").elements.pop().enabled
    assert codes(rt, ids["T1"], "shot") == []


async def test_create_assets_in_the_current_project(user: User, started, org):
    rt, ids = started
    define_episodic(org)
    # PX / EP01 / SH010 as the context: the assets go to PX
    ep = org.commands.execute(
        A, "entities.Entity", "create", {"type": "episode", "code": "EP01", "parent_id": ids["PX"]}
    )
    sh = org.commands.execute(
        A, "entities.Entity", "create", {"type": "shot", "code": "SH010", "parent_id": ep.aggregate_id}
    )
    org.catch_up()
    rt.context.set(EntityRef(sh.aggregate_id, "shot", "SH010", "PX / EP01 / SH010"))
    await user.open(URL)
    await user.should_see(marker="dd-context", retries=60)
    user.find(marker="dd-create-assets").click()
    await user.should_see("Create 1 assets entity, 4 asset types, 7 assets, 21 tasks under PX?", retries=60)
    user.find(marker="dd-assets-create").click()
    await user.should_see("Created 1 assets entity, 4 asset types, 7 assets, 21 tasks under PX", retries=100)

    await until(lambda: codes(rt, ids["PX"], "assets") == ["assets"], timeout=10)
    assets = child(rt, ids["PX"], "assets", "assets")
    await until(lambda: codes(rt, assets, "asset_type") == ["bg", "chars", "props", "sets"], timeout=10)
    props = child(rt, assets, "asset_type", "props")
    await until(lambda: codes(rt, props, "asset") == ["chair", "glass", "table"], timeout=10)
    table = child(rt, props, "asset", "table")
    await until(lambda: codes(rt, table, "task") == ["modeling", "rig", "surf"], timeout=10)

    # again: nothing left to create
    await user.should_not_see(marker="dd-assets-dialog", retries=60)
    user.find(marker="dd-create-assets").click()
    await user.should_see("Every asset already exists under PX.", retries=60)
    assert not user.find(marker="dd-assets-create").elements.pop().enabled


async def test_the_progress_tells_the_count_then_the_path_and_type(monkeypatch):
    import importlib

    demo_app = importlib.import_module("tgzr.edge.nice_apps.demo_data.app")  # the module, not its NiceApp

    async def direct(fn, *args):
        return fn(*args)

    texts: list[str] = []

    class Label:
        def set_text(self, text: str) -> None:
            texts.append(text)

    monkeypatch.setattr(demo_app, "io", direct)
    monkeypatch.setattr(demo_app, "_create", lambda item, parent: f"id-{item.code}")
    monkeypatch.setattr(demo_app, "_path_of", lambda entity_id: "PX / EP01")  # the run's parent
    items = [plan.Planned("shot", "SH010"), plan.Planned("task", "anim", parent=0)]
    assert await demo_app._run(items, "ep01-id", Label())
    assert texts == ["1/2 - Creating PX / EP01 / SH010 (shot)", "2/2 - Creating PX / EP01 / SH010 / anim (task)"]
