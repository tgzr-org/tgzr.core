"""Storages on a client (V3-D63): the NAS backend, this computer's configuration, pull, push,
create, delete, credentials renewed before they expire, explicit errors. No org: a fake
FakeOrg (tgzr.libs.storage.testing) answers the storage module's queries."""

from __future__ import annotations

import asyncio
import hashlib
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, SecretStr
from tgzr.libs.storage import (
    Conflict,
    InvalidPath,
    NoBackend,
    NotAllowed,
    NotConfigured,
    NotFound,
    StorageBackend,
    Storages,
    UnknownStorage,
    load_backends,
)
from tgzr.libs.storage.nas import NasBackend
from tgzr.libs.storage.service import BoundStorageService
from tgzr.libs.storage.testing import FakeOrg, row
from tgzr.orgs.modules.storage.contract import Credentials, StorageRow, StorageType, current_platform


def nas_row(name: str, root: Path) -> StorageRow:
    return row(name, "nas", {current_platform(): str(root)})


@pytest.fixture
def nas(tmp_path: Path) -> Path:
    root = tmp_path / "nas"
    (root / "shots" / "sh010").mkdir(parents=True)
    (root / "shots" / "sh010" / "comp.exr").write_bytes(b"exr")
    (root / "shots" / "sh010" / "empty").mkdir()
    (root / "readme.txt").write_text("hello")
    return root


@pytest.fixture
def storages(tmp_path: Path, nas: Path) -> Storages:
    org = FakeOrg([nas_row("projects", nas), nas_row("locked", nas)], granted={"projects"})
    s = org.storages(tmp_path / "apps" / "storage", {"nas": NasBackend})
    s.config.set_local_root("projects", str(tmp_path / "local"))
    return s


def test_the_nas_backend_is_installed():
    backends, broken = load_backends()
    assert backends["nas"] is NasBackend and broken == []


def test_pull_a_folder_and_a_file(storages, tmp_path):
    local = tmp_path / "local"
    with storages.storage("projects") as s:
        seen: list[tuple[int, int, str]] = []
        files = s.pull("shots", on_progress=lambda done, total, path: seen.append((done, total, path)))
        assert files == ["shots/sh010/comp.exr"]
        assert (local / "shots" / "sh010" / "comp.exr").read_bytes() == b"exr"
        assert (local / "shots" / "sh010" / "empty").is_dir()  # empty folders too
        assert seen == [(0, 1, "shots/sh010/comp.exr"), (1, 1, "")]
        assert s.pull("readme.txt") == ["readme.txt"]
        assert s.pull() == []  # the whole storage: every file is in sync, nothing to copy


def test_push_create_list_delete(storages, tmp_path, nas):
    local = tmp_path / "local"
    (local / "shots" / "sh020" / "plates").mkdir(parents=True)
    (local / "shots" / "sh020" / "comp.exr").write_bytes(b"new")
    with storages.storage("projects") as s:
        assert s.push("shots/sh020") == ["shots/sh020/comp.exr"]
        assert (nas / "shots" / "sh020" / "comp.exr").read_bytes() == b"new"
        assert (nas / "shots" / "sh020" / "plates").is_dir()
        s.create("shots/sh030", folder=True)
        s.create("shots/sh030/notes.txt")
        assert (nas / "shots" / "sh030" / "notes.txt").read_bytes() == b""
        with pytest.raises(Exception, match="exists"):
            s.create("shots/sh030/notes.txt")
        names = [(e.name, e.is_dir) for e in s.list("shots")]
        assert names == [("sh010", True), ("sh020", True), ("sh030", True)]
        s.delete("shots/sh020")
        assert not (nas / "shots" / "sh020").exists() and (local / "shots" / "sh020").exists()  # local copy stays
        with pytest.raises(NotFound):
            s.delete("shots/nope")


def test_paths_stay_inside_the_storage(storages):
    with storages.storage("projects") as s:
        for bad in ("../etc", "shots/../../x", "C:/Windows"):
            with pytest.raises(InvalidPath):
                s.pull(bad)
        with pytest.raises(InvalidPath, match="not its root"):
            s.delete("")
        assert s.stat("./shots//sh010/").is_dir  # cleaned


def test_errors_say_what_to_do(storages, tmp_path):
    with pytest.raises(UnknownStorage, match="no storage 'nope'"):
        storages.storage("nope")
    storages.config.set_local_root("locked", str(tmp_path / "l2"))
    with pytest.raises(NotAllowed, match="ask an admin to grant"):
        storages.storage("locked").list()
    storages.config.set_local_root("projects", None)
    with pytest.raises(NotConfigured, match="set the local folder of storage 'projects'"):
        storages.storage("projects")
    storages.session.rows.append(row("code", "github", {}))
    with pytest.raises(NoBackend, match="no backend for storage type 'github'"):
        storages.storage("code")


def test_a_nas_without_this_platform_s_folder(tmp_path):
    other = "linux" if current_platform() != "linux" else "darwin"
    far = row("far", "nas", {other: "/mnt/x"})
    s = FakeOrg([far]).storages(tmp_path, {"nas": NasBackend})
    s.config.set_local_root("far", str(tmp_path / "l"))
    with pytest.raises(NotConfigured, match="no folder for"):
        s.storage("far").list()


# -- a brokered type: credentials renewed, client secrets in the keyring ----------------------


class TokenConfig(BaseModel):
    bucket: str


class TokenClient(BaseModel):
    user: str
    token: SecretStr


TOKEN = StorageType(name="token", title="Token", config=TokenConfig, client=TokenClient)


class TokenBackend(StorageBackend):
    type = TOKEN
    built: list[str] = []

    def __init__(self, config: Any, credentials: Credentials, client: Any) -> None:
        super().__init__(config, credentials, client)
        TokenBackend.built.append(credentials.values["key"])

    def stat(self, path: str):
        return None

    def list(self, path: str):
        return []


def test_credentials_are_renewed_before_they_expire(tmp_path):
    counter = iter(range(100))

    def issue(name: str) -> Credentials:
        n = next(counter)
        expires = datetime.now(timezone.utc) + timedelta(seconds=60 if n == 0 else 3600)
        return Credentials(values={"key": f"k{n}"}, expires_at=expires)

    s = FakeOrg([row("bucket", "token", {"bucket": "b"})], credentials=issue).storages(
        tmp_path, {"token": TokenBackend}
    )
    s.config.set_local_root("bucket", str(tmp_path / "l"))
    with pytest.raises(NotConfigured, match="set user, token of storage 'bucket'"):
        s.storage("bucket")
    s.config.set_client("bucket", TokenClient, {"user": "ben", "token": "ghp_secret"})
    assert "ghp_secret" not in (tmp_path / "config.json").read_text()  # in the keyring
    TokenBackend.built.clear()
    with s.storage("bucket") as b:
        assert b._client.token.get_secret_value() == "ghp_secret"
        b.list()  # k0 expires within 5 minutes: renewed at the next use
        b.list()
        b.list()
    assert TokenBackend.built == ["k0", "k1"]


def test_the_service_runs_in_a_thread(storages, tmp_path):
    class Bound(BoundStorageService):
        def storages_api(self) -> Storages:
            return storages

    service = Bound(provider=None)
    rows = asyncio.run(service.storages())
    assert [r.name for r in rows] == ["projects", "locked"]
    assert asyncio.run(service.pull("projects", "readme.txt")) == ["readme.txt"]
    assert (tmp_path / "local" / "readme.txt").read_text() == "hello"


def test_browse_shows_where_each_item_is(storages, tmp_path):
    local = tmp_path / "local"
    (local / "shots" / "sh010").mkdir(parents=True)
    (local / "shots" / "sh010" / "comp.exr").write_bytes(b"exr")  # in both
    (local / "shots" / "sh010" / "new.exr").write_bytes(b"new")  # only here: push it
    (local / "shots" / "sh090" / "plates").mkdir(parents=True)  # a folder only here
    with storages.storage("projects") as s:
        items = {i.name: i.where for i in s.browse("shots/sh010")}
        assert items == {"empty": "storage", "comp.exr": "both", "new.exr": "local"}
        assert [i.name for i in s.browse("shots/sh010")] == ["empty", "comp.exr", "new.exr"]  # folders first
        assert [(i.path, i.where) for i in s.browse("shots/sh090")] == [("shots/sh090/plates", "local")]
        with pytest.raises(NotFound, match="nor on this computer"):
            s.browse("shots/nope")


def _touch(path: Path, data: bytes, later: int = 0) -> None:
    """Write ``data``; ``later`` seconds after the file's previous time (statuses compare times)."""
    before = path.stat().st_mtime if path.exists() else None
    path.write_bytes(data)
    if before is not None:
        os.utime(path, (before + later, before + later))


def test_statuses_and_conflicts(storages, tmp_path, nas):
    local = tmp_path / "local"
    with storages.storage("projects") as s:
        s.pull("shots")
        comp = "shots/sh010/comp.exr"
        assert {i.name: i.state for i in s.browse("shots/sh010")} == {"empty": "both", "comp.exr": "in_sync"}
        assert s.push("shots") == []  # in sync: nothing to copy
        _touch(local / comp, b"exr v2", later=5)  # changed here
        assert s.browse("shots/sh010")[1].status == "changed_here"
        with pytest.raises(Conflict, match="changed on this computer") as refused:
            s.pull("shots")
        assert refused.value.paths == [comp]
        assert s.push("shots") == [comp] and (nas / comp).read_bytes() == b"exr v2"
        assert s.browse("shots/sh010")[1].status == "in_sync"
        _touch(nas / comp, b"exr v3 from elsewhere", later=10)  # changed in the storage
        assert s.browse("shots/sh010")[1].status == "changed_there"
        with pytest.raises(Conflict, match="changed in storage 'projects'"):
            s.push("shots")
        _touch(local / comp, b"exr v4", later=20)  # and here: both
        assert s.browse("shots/sh010")[1].status == "conflict"
        with pytest.raises(Conflict):
            s.pull(comp)
        assert (local / comp).read_bytes() == b"exr v4"  # nothing copied
        assert s.pull(comp, force=True) == [comp]
        assert (local / comp).read_bytes() == b"exr v3 from elsewhere"
        assert s.browse("shots/sh010")[1].status == "in_sync"


def test_pushes_are_stamped_and_inspectable(storages, tmp_path, nas):
    local = tmp_path / "local"
    (local / "shots").mkdir(parents=True)
    (local / "shots" / "new.exr").write_bytes(b"new")
    with storages.storage("projects") as s:
        s.push("shots/new.exr")
        assert (nas / "shots" / ".tgzr" / "storage_md" / "new.exr.json").is_file()  # the sidecar
        assert [e.name for e in s.list("shots")] == ["new.exr", "sh010"]  # never listed
        d = s.details("shots/new.exr")
        assert d.status == "in_sync" and d.same_content is True
        assert d.stamp is not None and d.stamp.pushed_by == "member-1"  # an opaque id, not a name
        assert d.stamp.hash == hashlib.sha256(b"new").hexdigest()
        assert d.recorded is not None and d.recorded.copied == "push"
        _touch(nas / "shots" / "new.exr", b"edited on the NAS", later=5)
        assert s.details("shots/new.exr").stamp is None  # changed outside tgzr: the stamp is stale
        s.delete("shots/new.exr")
        assert not (nas / "shots" / ".tgzr" / "storage_md" / "new.exr.json").exists()
        with pytest.raises(InvalidPath, match="tgzr's own"):
            s.pull("shots/.tgzr")


def test_a_file_never_copied_from_here(storages, tmp_path, nas):
    """Another computer pushed it; this one has the same file: adopted, not a conflict."""
    local = tmp_path / "local"
    (local / "shots" / "sh040").mkdir(parents=True)
    (local / "shots" / "sh040" / "a.exr").write_bytes(b"same")
    (local / "shots" / "sh040" / "b.exr").write_bytes(b"mine")
    with storages.storage("projects") as s:
        s.push("shots/sh040")
    other = tmp_path / "other"  # another computer's record
    org = FakeOrg([nas_row("projects", nas)])
    elsewhere = org.storages(tmp_path / "other-apps", {"nas": NasBackend})
    elsewhere.config.set_local_root("projects", str(other))
    (other / "shots" / "sh040").mkdir(parents=True)
    (other / "shots" / "sh040" / "a.exr").write_bytes(b"same")
    (other / "shots" / "sh040" / "b.exr").write_bytes(b"theirs")
    with elsewhere.storage("projects") as s:
        assert {i.name: i.status for i in s.browse("shots/sh040")} == {"a.exr": "unknown", "b.exr": "unknown"}
        with pytest.raises(Conflict) as refused:
            s.pull("shots/sh040")
        assert refused.value.paths == ["shots/sh040/b.exr"]  # a.exr: same content, by its stamp
        assert s.browse("shots/sh040")[0].status == "in_sync"
