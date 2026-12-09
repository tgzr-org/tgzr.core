"""Storage and the Entity Browser through naming (V3-D64), against a live org with project PX
and its tasks T1 and T2: Browse Files in the Entity Browser's details, Show in Entity
Browser in a storage item's menu (actions, V3-D58)."""

from __future__ import annotations

import importlib

import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.tasks.server
from nc_helpers import FakeAgent, client_runtime
from nc_live import *  # noqa: F403 - the live org fixtures
from nicegui.testing import User
from tgzr.edge.nice_client.ui import build_ui, prepare
from tgzr.orgs.modules.naming.server import module as naming_module
from tgzr.orgs.modules.storage.contract import current_platform
from tgzr.orgs.modules.storage.server import module as storage_module
from tgzr.orgs.org.auth import system_principal

A = system_principal("test")


def _texts(user: User, marker: str) -> list[str]:
    return [e.text for e in user.find(marker=marker).elements]  # type: ignore[attr-defined]


@pytest.fixture
def first_party_modules():
    return [
        tgzr.orgs.modules.directory.server.module,
        tgzr.orgs.modules.tasks.server.module,
        storage_module,
        naming_module,
    ]


@pytest.fixture
def started(nc_live, org, issuer, tmp_path):
    url, ids = nc_live
    nas = tmp_path / "nas"
    (nas / "PX" / "T1").mkdir(parents=True)
    (nas / "PX" / "T1" / "notes.txt").write_text("notes")
    org.commands.execute(
        A, "storage.Storage", "create", {"name": "projects", "type": "nas", "config": {current_platform(): str(nas)}}
    )
    org.catch_up()
    # Imported here: NiceGUI's test harness unloads the apps' modules after each test.
    browser_app = importlib.import_module("tgzr.edge.nice_apps.entity_browser.app").app
    storage_app = importlib.import_module("tgzr.edge.nice_apps.storage.app").app
    core = importlib.import_module("tgzr.edge.nice_apps.storage.core")
    core.reset()
    rt = client_runtime(
        url, issuer.token(sub="alice"), plugins=[browser_app, storage_app], agent=FakeAgent(), home=tmp_path / "home"
    )
    prepare(rt)
    build_ui(rt)
    yield rt, ids, tmp_path
    core.reset()


async def test_browse_files_from_the_entity_browser(user: User, started):
    rt, ids, tmp_path = started
    await user.open("/apps/entity_browser")
    await user.should_see(marker="eb-item-PX", retries=100)  # the client starts two apps first
    user.find(marker="eb-item-PX").click()
    await user.should_see(marker="eb-item-T1")
    user.find(marker="eb-item-T1").click()
    await user.should_see(marker="eb-crumb-T1")  # T1's details
    await user.should_see(marker="action-storage.browse_files")  # the org has naming and storage
    user.find(marker="action-storage.browse_files").click()
    await user.should_see(marker="st-paths-dialog", retries=100)  # the org answers first
    assert _texts(user, "st-paths-storage-value") == ["PX/T1"]  # default scheme: the codes
    await user.should_see(marker="st-paths-unset-projects")  # no local folder on this computer yet
    user.find(marker="st-paths-storage").click()  # copy the storage path
    await user.should_see("Copied PX/T1")
    await user.should_see(marker="action-storage.show_in_storage")  # the storage's row toolbar
    user.find(marker="st-paths-close").click()
    local = tmp_path / "local"
    core = importlib.import_module("tgzr.edge.nice_apps.storage.core")
    storage_app = importlib.import_module("tgzr.edge.nice_apps.storage.app").app
    core.storages_of(storage_app.context).config.set_local_root("projects", str(local))
    # one storage set on this computer: no dialog, its browser at the path (Show in Storage)
    user.find(marker="action-storage.browse_files").click()
    await user.should_see(marker="st-entry-PX/T1/notes.txt", retries=100)


async def test_show_in_entity_browser_from_a_storage_item(user: User, started):
    rt, ids, tmp_path = started
    core = importlib.import_module("tgzr.edge.nice_apps.storage.core")
    storage_app = importlib.import_module("tgzr.edge.nice_apps.storage.app").app
    core.storages_of(storage_app.context).config.set_local_root("projects", str(tmp_path / "local"))
    await user.open("/apps/storage/browse/projects?path=PX/T1")
    await user.should_see(marker="st-menu-PX/T1/notes.txt", retries=100)
    # a file the scheme did not name, in T1's folder: T1 (the deepest entity). The action needs
    # the naming module: it shows once the client has read the org's modules.
    await user.should_see(marker="action-menu-entity_browser.show_storage_item", retries=100)
    user.find(marker="action-menu-entity_browser.show_storage_item").click()
    await user.should_see(marker="eb-crumb-T1", retries=100)
