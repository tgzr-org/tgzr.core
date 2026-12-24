"""Storage in the client (NiceGUI's user simulation): the storages and this computer's folder,
the admin's form with its secrets picker and grants, browsing, pulling, pushing, the service."""

from __future__ import annotations

import asyncio
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from typing import Any

import pytest
from nicegui import ui
from nicegui.element_filter import ElementFilter
from nicegui.testing import User
from nicegui.testing.user_interaction import UserInteraction
from tgzr.edge.nice_apps.storage import app as storage_app
from tgzr.edge.nice_apps.storage import core
from tgzr.edge.nice_client.app_manager import NiceAppManager
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP, load_plugins
from tgzr.edge.storage.s3 import S3Backend
from tgzr.libs.storage import StorageService
from tgzr.libs.storage.nas import NasBackend
from tgzr.libs.storage.testing import FakeOrg, row
from tgzr.orgs.contract.builtins import access
from tgzr.orgs.contract.builtins.secrets import SecretRow
from tgzr.orgs.modules.storage import contract
from tgzr.orgs.modules.storage.contract import TypeRow, current_platform


def _menu_items(user: User, path: str) -> list[Any]:
    """The Storage app's action items in the menu of the row of ``path``."""
    with user.client:
        items = ElementFilter(kind=ui.menu_item, local_scope=False).within(marker=f"st-entry-{path}")
        return [e for e in items if any(m.startswith("action-menu-storage.") for m in e._markers)]


def item_actions(user: User, path: str) -> list[str]:
    """The ids of the Storage app's actions in an item's menu, in their order."""
    out = []
    for e in _menu_items(user, path):
        out += [m.removeprefix("action-menu-storage.") for m in e._markers if m.startswith("action-menu-storage.")]
    return out


def folder_actions(user: User) -> list[str]:
    """The ids of the Storage app's actions in the shown folder's menu, in their order."""
    with user.client:
        items = ElementFilter(kind=ui.menu_item, local_scope=False).within(marker="st-folder-menu")
        markers = [m for e in items for m in e._markers]
    return [m.removeprefix("action-menu-storage.") for m in markers if m.startswith("action-menu-storage.")]


def click_folder_action(user: User, action_id: str) -> None:
    with user.client:
        found = [
            e
            for e in ElementFilter(kind=ui.menu_item, local_scope=False).within(marker="st-folder-menu")
            if f"action-menu-storage.{action_id}" in e._markers
        ]
    assert len(found) == 1, (action_id, folder_actions(user))
    UserInteraction(user, set(found), None).click()


def item_action(user: User, path: str, action_id: str) -> None:
    """Click one of an item's menu actions (each row has its own menu: same markers)."""
    found = [e for e in _menu_items(user, path) if f"action-menu-storage.{action_id}" in e._markers]
    assert len(found) == 1, (path, action_id, item_actions(user, path))
    UserInteraction(user, set(found), None).click()


EP = EntryPoint("storage", "tgzr.edge.nice_apps.storage:StoragePlugin", ENTRY_POINT_GROUP)
ORG = "https://org.test"


class Result:
    def __init__(self, aggregate_id: str) -> None:
        self.aggregate_id = aggregate_id


class AppOrg(FakeOrg):
    """FakeOrg, plus what the Storages page reads and the admin's commands."""

    def __init__(self, *args: Any, admin: bool = False, denied: frozenset[str] = frozenset(), **kw: Any) -> None:
        super().__init__(*args, **kw)
        self.admin = admin
        self.denied = denied  # permissions refused even to the admin (a storage manager's)
        self.tuples: dict[str, list[str]] = {}
        self.commands: list[tuple[str, Any, str | None]] = []

    def query(self, ref: Any, params: Any = None) -> Any:
        if ref.name == contract.types.name:
            return [
                TypeRow(name="nas", title="NAS", config_schema={}, client_schema={}),
                TypeRow(name="s3", title="S3", config_schema={}, client_schema={}),
            ]
        if ref.name == access.check.name:
            return access.CheckResult(allowed=self.admin and params.permission not in self.denied, reason="")
        if ref.name == access.who.name:
            return [
                access.Holder(subject=s, relation="user", object=params.object)
                for s in self.tuples.get(params.object, [])
            ]
        if ref.name == "secrets.list":
            return [SecretRow(id="s1", name="s3-key")]
        return super().query(ref, params)

    def command(self, ref: Any, payload: Any, *, aggregate_id: str | None = None) -> Result:
        data = payload if isinstance(payload, dict) else payload.model_dump()
        self.commands.append((ref.name, data, aggregate_id))
        if ref.name == contract.create_storage.name:
            self.rows.append(row(data["name"], data["type"], data["config"]))
            return Result(f"id-{data['name']}")
        if ref.name == access.grant.name:
            self.tuples.setdefault(data["object"], []).append(data["subject"])
        if ref.name == access.revoke.name:
            self.tuples[data["object"]].remove(data["subject"])
        if ref.name == contract.delete_storage.name:
            self.rows = [r for r in self.rows if r.id != aggregate_id]
        return Result(aggregate_id or "")


def test_the_entry_point_is_declared():
    declared = [ep.value for ep in entry_points(group=ENTRY_POINT_GROUP) if ep.name == "storage"]
    assert declared == ["tgzr.edge.nice_apps.storage:StoragePlugin"]
    assert list(storage_app.pages) == ["/", "/browse/{name}"]


@pytest.fixture
def nas(tmp_path: Path) -> Path:
    root = tmp_path / "nas"
    (root / "shots" / "sh010").mkdir(parents=True)
    (root / "shots" / "sh010" / "comp.exr").write_bytes(b"exr")
    return root


async def _start(tmp_path: Path, org: AppOrg):
    core.reset()
    manager = NiceAppManager(load_plugins([EP]))
    manager.setup(org_url=ORG)
    assert manager.report.refused == []
    await manager.startup()
    storages = org.storages(tmp_path / "cfg", {"nas": NasBackend, "s3": S3Backend})
    core.install(storage_app.context, storages)

    @ui.page("/")
    @ui.page("/{_:path}")
    async def root() -> None:
        async def enter(_app) -> bool:
            return True

        ui.sub_pages(manager.routes(enter))
        await manager.connect()

    return manager, storages


@pytest.fixture
async def member(tmp_path, nas):
    org = AppOrg([row("projects", "nas", {current_platform(): str(nas)})])
    manager, storages = await _start(tmp_path, org)
    yield manager, storages, org
    core.reset()


@pytest.fixture
async def admin(tmp_path, nas):
    org = AppOrg([row("projects", "nas", {current_platform(): str(nas)})], admin=True)
    manager, storages = await _start(tmp_path, org)
    yield manager, storages, org
    core.reset()


async def test_a_member_sets_this_computer_s_folder(user: User, member, tmp_path, nas):
    _manager, storages, _org = member
    await user.open("/apps/storage")
    await user.should_see(marker="st-storage-projects")
    await user.should_not_see(marker="st-new")  # not an admin
    await user.should_not_see(marker="st-edit-projects")
    user.find(marker="st-local-projects").type("relative/path")
    user.find(marker="st-local-save-projects").click()
    assert storages.local_root("projects") is None  # refused: not a whole path
    local = tmp_path / "local"
    user.find(marker="st-local-projects").clear().type(str(nas))
    user.find(marker="st-local-save-projects").click()
    await user.should_see("copy files onto themselves")  # the NAS folder itself (V3-D71)
    assert storages.local_root("projects") is None
    user.find(marker="st-local-projects").clear().type(str(local))
    user.find(marker="st-local-save-projects").click()
    await user.should_see("local folder saved")
    assert storages.local_root("projects") == local
    assert (local / ".tgzr" / "local_folder.json").is_file()  # created with its marker


async def test_browse_shows_where_items_are_and_acts_on_them(user: User, member, tmp_path, nas, monkeypatch):
    revealed: list[Path] = []
    monkeypatch.setattr("tgzr.edge.nice_client.host.reveal_locally", revealed.append)  # tests run as "browser"
    _manager, storages, _org = member
    local = tmp_path / "local"
    storages.config.set_local_root("projects", str(local))
    (local / "shots" / "sh010").mkdir(parents=True)
    (local / "shots" / "sh010" / "new.exr").write_bytes(b"new")  # only here
    await user.open("/apps/storage/browse/projects")
    await user.should_see(marker="st-where-both-shots")  # the folder exists in both places
    user.find(marker="st-open-shots").click()  # the URL holds the folder
    await user.should_see(marker="st-open-shots/sh010")
    user.find(marker="st-open-shots/sh010").click()
    await user.should_see(marker="st-where-storage-shots/sh010/comp.exr")  # pull it
    await user.should_see(marker="st-where-local-shots/sh010/new.exr")  # push it
    # the item menu: this app's actions (V3-D58), those that apply to the item
    assert item_actions(user, "shots/sh010/new.exr") == ["details", "reveal_in_file_manager", "copy_local_path"]
    assert item_actions(user, "shots/sh010/comp.exr") == ["details", "copy_local_path", "delete"]
    user.find(marker="st-pull-shots/sh010/comp.exr").click()  # the item's menu
    await user.should_see("1 file(s) copied to this computer")
    await user.should_see(marker="st-where-in_sync-shots/sh010/comp.exr")
    assert (local / "shots" / "sh010" / "comp.exr").read_bytes() == b"exr"
    user.find(marker="st-push-shots/sh010/new.exr").click()
    await user.should_see("1 file(s) copied to projects")
    await user.should_see(marker="st-where-in_sync-shots/sh010/new.exr")
    assert (nas / "shots" / "sh010" / "new.exr").read_bytes() == b"new"
    item_action(user, "shots/sh010/new.exr", "reveal_in_file_manager")  # the file manager (Host.reveal)
    await asyncio.sleep(0.2)
    assert revealed == [local / "shots" / "sh010" / "new.exr"]
    item_action(user, "shots/sh010/new.exr", "copy_local_path")  # where it is on this computer
    await user.should_see(f"Copied {local / 'shots' / 'sh010' / 'new.exr'}")
    assert folder_actions(user) == ["new_folder", "new_file", "delete"]  # the folder's menu
    click_folder_action(user, "new_folder")
    await user.should_see(marker="st-new-entry-name")  # its dialog opens in an async handler
    user.find(marker="st-new-entry-name").type("plates")
    user.find(marker="st-new-entry-create").click()
    await user.should_see(marker="st-open-shots/sh010/plates")
    assert (local / "shots" / "sh010" / "plates").is_dir()  # on this computer only
    assert not (nas / "shots" / "sh010" / "plates").exists()
    # not in the storage: nothing to delete there
    assert item_actions(user, "shots/sh010/plates") == ["open_folder", "reveal_in_file_manager", "copy_local_path"]
    (nas / "shots" / "sh010" / "old.exr").write_bytes(b"old")  # added elsewhere
    user.find(marker="action-storage.refresh").click()
    await user.should_see(marker="st-where-storage-shots/sh010/old.exr")
    item_action(user, "shots/sh010/old.exr", "delete")
    await user.should_see(marker="st-del-confirm")
    user.find(marker="st-del-confirm").click()
    await user.should_not_see(marker="st-entry-shots/sh010/old.exr")
    assert not (nas / "shots" / "sh010" / "old.exr").exists()
    (nas / "shots" / "sh010" / "late.exr").write_bytes(b"late")  # added elsewhere
    user.find(marker="action-storage.refresh").click()
    await user.should_see(marker="st-where-storage-shots/sh010/late.exr")
    item_action(user, "shots/sh010/new.exr", "details")  # who pushed it, by name
    await user.should_see(marker="st-details-dialog")
    await user.should_see("by Ben")
    await user.should_see("the same on both sides")


async def test_a_conflicting_pull_asks_first(user: User, member, tmp_path, nas):
    _manager, storages, _org = member
    local = tmp_path / "local"
    storages.config.set_local_root("projects", str(local))
    (local / "shots" / "sh010").mkdir(parents=True)
    (local / "shots" / "sh010" / "comp.exr").write_bytes(b"my version")  # never copied, different
    await user.open("/apps/storage/browse/projects?path=shots/sh010")
    await user.should_see(marker="st-where-unknown-shots/sh010/comp.exr")
    user.find(marker="st-pull-shots/sh010/comp.exr").click()
    await user.should_see(marker="st-conflict-dialog")
    assert (local / "shots" / "sh010" / "comp.exr").read_bytes() == b"my version"  # nothing copied yet
    user.find(marker="st-conflict-overwrite").click()
    await user.should_see("1 file(s) copied to this computer")
    await user.should_see(marker="st-where-in_sync-shots/sh010/comp.exr")
    assert (local / "shots" / "sh010" / "comp.exr").read_bytes() == b"exr"


async def test_the_url_opens_a_folder(user: User, member, tmp_path, nas):
    _manager, storages, _org = member
    storages.config.set_local_root("projects", str(tmp_path / "local"))
    await user.open("/apps/storage/browse/projects?path=shots/sh010")  # a reload or a link
    await user.should_see(marker="st-entry-shots/sh010/comp.exr")
    await user.should_see(marker="st-folder-menu")
    assert "delete" in folder_actions(user)  # not the root: the folder can be deleted
    user.find(marker="st-crumb-root").click()
    await user.should_see(marker="st-entry-shots")
    assert "delete" not in folder_actions(user)
    await user.open("/apps/storage/browse/projects?path=../etc")
    await user.should_see(marker="st-browse-error")


async def test_a_folder_that_does_not_exist_yet(user: User, member, tmp_path, nas):
    _manager, storages, _org = member
    local = tmp_path / "local"
    storages.config.set_local_root("projects", str(local))
    await user.open("/apps/storage/browse/projects?path=shots/sh020/anim")  # Show in Storage, a folder
    await user.should_see(marker="st-missing-folder")
    await user.should_see(marker="st-crumb-missing-shots/sh020")  # warning color, "Does not exist yet"
    await user.should_see(marker="st-crumb-missing-shots/sh020/anim")
    await user.should_not_see(marker="st-crumb-missing-shots")  # in the storage
    await user.should_not_see(marker="action-storage.pull")  # nothing to copy
    await user.should_see(marker="st-folder-menu")
    assert folder_actions(user) == []  # New folder, New file: once it exists
    user.find(marker="action-storage.create_folder").click()  # on this computer
    await user.should_see(marker="st-empty")
    assert (local / "shots" / "sh020" / "anim").is_dir()
    assert not (nas / "shots" / "sh020").exists()
    await user.should_not_see(marker="action-storage.create_folder")
    await user.should_see(marker="action-storage.push")


async def test_a_file_that_does_not_exist_yet(user: User, member, tmp_path, nas):
    _manager, storages, _org = member
    local = tmp_path / "local"
    storages.config.set_local_root("projects", str(local))
    # Show in Storage, a file: its folder (missing too), showing the file
    await user.open("/apps/storage/browse/projects?path=shots/sh030&item=sh030-layout.blend")
    await user.should_see(marker="st-missing-folder")
    path = "shots/sh030/sh030-layout.blend"
    await user.should_see(marker=f"st-where-missing-{path}")
    await user.should_not_see(marker=f"st-pull-{path}")  # its own toolbar and menu, not an item's
    await user.should_see(marker=f"st-menu-{path}")
    user.find(marker="action-storage.create_empty_file").click()
    await user.should_see(marker=f"st-where-local-{path}")  # now a file on this computer only
    assert (local / "shots" / "sh030" / "sh030-layout.blend").read_bytes() == b""
    await user.should_not_see(marker=f"st-where-missing-{path}")
    # an existing file asked for: listed as usual
    await user.open("/apps/storage/browse/projects?path=shots/sh010&item=comp.exr")
    await user.should_see(marker="st-where-storage-shots/sh010/comp.exr")
    await user.should_not_see(marker="st-where-missing-shots/sh010/comp.exr")


async def test_browse_says_what_is_missing(user: User, member):
    await user.open("/apps/storage/browse/projects")
    await user.should_see("set the local folder of storage 'projects' on this computer")


async def test_an_admin_creates_grants_and_deletes(user: User, admin, tmp_path):
    _manager, _storages, org = admin
    await user.open("/apps/storage")
    await user.should_see(marker="st-holders-none-projects")
    user.find(marker="st-grant-members-projects").click()
    await user.should_see(marker="st-holder-projects")
    assert org.tuples == {"storage:storage:id-projects": ["org:self#member"]}
    user.find(marker="st-new").click()
    user.find(marker="st-new-name").type("renders")
    user.find("Linux").type("/mnt/renders")
    user.find(marker="st-new-create").click()
    await user.should_see("Storage renders created")
    created = [c for c in org.commands if c[0] == contract.create_storage.name]
    assert created[0][1]["config"] == {"linux": "/mnt/renders", "windows": None, "darwin": None}
    assert org.tuples["storage:storage:id-renders"] == ["org:self#member"]  # every member, by default
    await user.should_see(marker="st-storage-renders")
    user.find(marker="st-edit-renders").click()
    await user.should_see(marker="st-edit-dialog")  # its dialog opens in an async handler
    user.find(marker="st-edit-description").type("final frames")
    user.find("Windows").type(r"R:\renders")
    user.find(marker="st-edit-save").click()
    await user.should_see("renders saved")
    name, update, target = org.commands[-1]
    assert (name, target) == (contract.update_storage.name, "id-renders")
    assert update == {
        "config": {"linux": "/mnt/renders", "windows": r"R:\renders", "darwin": None},
        "description": "final frames",
    }
    user.find(marker="st-delete-renders").click()
    await user.should_see(marker="st-delete-confirm")  # its dialog opens in an async handler
    user.find(marker="st-delete-confirm").click()
    await user.should_not_see(marker="st-storage-renders")
    assert org.commands[-1] == (contract.delete_storage.name, {}, "id-renders")


async def test_the_service_moves_files_by_name(member, tmp_path):
    manager, storages, _org = member
    storages.config.set_local_root("projects", str(tmp_path / "local"))
    impl = manager.service(StorageService)  # Storage's own implementation
    assert [r.name for r in await impl.storages()] == ["projects"]
    assert await impl.pull("projects", "shots") == ["shots/sh010/comp.exr"]
    assert (tmp_path / "local" / "shots" / "sh010" / "comp.exr").exists()


async def test_a_storage_manager_without_secrets_read_is_told_why_the_picker_is_empty(user: User, tmp_path, nas):
    org = AppOrg(
        [row("projects", "nas", {current_platform(): str(nas)})], admin=True, denied=frozenset({"secrets:read"})
    )
    await _start(tmp_path, org)
    try:
        await user.open("/apps/storage")
        user.find(marker="st-new").click()
        user.find(marker="st-new-type").click()
        user.find("S3").click()
        await user.should_see("Secret access key")
        (picker,) = [e for e in user.find("Secret access key").elements if hasattr(e, "options")]
        assert picker.options == []  # no names: s3-key exists, but may not be read
        assert "You may not see the org's secrets" in picker.props["hint"]
    finally:
        core.reset()


async def test_an_admin_defines_an_s3_storage_with_a_secret(user: User, admin):
    """The S3 form: the secret picker, and an empty optional field saved as null (AWS)."""
    _manager, _storages, org = admin
    await user.open("/apps/storage")
    user.find(marker="st-new").click()
    user.find(marker="st-new-name").type("renders")
    user.find(marker="st-new-type").click()
    user.find("S3").click()
    await user.should_see("Role arn")
    user.find("Bucket").type("studio")
    user.find("Access key id").type("AKIAORG")
    user.find("Role arn").type("arn:aws:iam::123456789012:role/tgzr")
    user.find("Secret access key").click()  # the org's secrets
    user.find("s3-key").click()
    user.find(marker="st-new-create").click()
    await user.should_see("Storage renders created")
    (name, payload, _target) = next(c for c in org.commands if c[0] == contract.create_storage.name)
    assert payload["type"] == "s3"
    assert payload["config"] == {
        "bucket": "studio",
        "prefix": "",
        "region": "us-east-1",
        "endpoint_url": None,  # left empty: AWS
        "access_key_id": "AKIAORG",
        "secret_access_key": "s3-key",
        "role_arn": "arn:aws:iam::123456789012:role/tgzr",
        "duration": 3600,
    }


def test_the_folder_tile_is_offered_in_the_folder_menu_only():
    from tgzr.orgs.modules.storage.contract import StorageItemRef

    info = storage_app.widgets["folder"]
    folder = StorageItemRef("projects", "shots/sh010", True)
    assert info.offered("storage.folder_menu", folder)  # Add to Home Screen (the home screen's action)
    assert not info.offered("storage.item_menu", folder)  # not in an item's menu, even a folder's
    assert info.options_of(folder) == {"storage": "projects", "path": "shots/sh010", "color": ""}
