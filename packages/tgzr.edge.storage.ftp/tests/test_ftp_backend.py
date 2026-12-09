"""The FTP backend (V3-D63) against a local pyftpdlib server (plain FTP: the test server has no
certificate; FTPS uses the same calls after ``prot_p``)."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import ThreadedFTPServer
from tgzr.edge.storage.ftp import FtpBackend
from tgzr.libs.storage import NotFound, StorageError, load_backends
from tgzr.libs.storage.testing import FakeOrg, row
from tgzr.orgs.modules.storage.contract import Credentials


@pytest.fixture
def server(tmp_path: Path):
    served = tmp_path / "served"
    (served / "partner" / "shots" / "sh010").mkdir(parents=True)
    (served / "partner" / "shots" / "sh010" / "comp.exr").write_bytes(b"exr")
    (served / "outside.txt").write_text("not in the storage")
    authorizer = DummyAuthorizer()
    authorizer.add_user("ben", "pw", str(served), perm="elradfmwMT")
    handler = type("Handler", (FTPHandler,), {"authorizer": authorizer, "auth_failed_timeout": 0})
    srv = ThreadedFTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=srv.serve_forever, kwargs={"timeout": 0.1, "handle_exit": False}, daemon=True)
    thread.start()
    yield served, srv.address[1]
    srv.close_all()


def _storages(tmp_path: Path, port: int, password: str = "pw"):
    config = {"host": "127.0.0.1", "port": port, "root": "/partner", "tls": False, "user": "ben", "password": "ftp-pw"}
    org = FakeOrg([row("partner", "ftp", config)], credentials=Credentials(values={"password": password}))
    storages = org.storages(tmp_path / "cfg", {"ftp": FtpBackend})
    storages.config.set_local_root("partner", str(tmp_path / "local"))
    return storages


def test_the_backend_is_installed():
    backends, _ = load_backends()
    assert backends["ftp"] is FtpBackend


def test_pull_push_create_delete(server, tmp_path):
    served, port = server
    local = tmp_path / "local"
    with _storages(tmp_path, port).storage("partner") as s:
        assert s.pull("shots") == ["shots/sh010/comp.exr"]
        assert (local / "shots" / "sh010" / "comp.exr").read_bytes() == b"exr"
        (local / "shots" / "sh020" / "plates").mkdir(parents=True)
        (local / "shots" / "sh020" / "comp.exr").write_bytes(b"new")
        assert s.push("shots/sh020") == ["shots/sh020/comp.exr"]
        assert (served / "partner" / "shots" / "sh020" / "comp.exr").read_bytes() == b"new"
        assert (served / "partner" / "shots" / "sh020" / "plates").is_dir()
        sidecar = served / "partner" / "shots" / "sh020" / ".tgzr" / "storage_md" / "comp.exr.json"
        assert sidecar.is_file()  # the stamp
        assert [e.name for e in s.list("shots/sh020")] == ["comp.exr", "plates"]  # never listed
        d = s.details("shots/sh020/comp.exr")
        assert d.status == "in_sync" and d.same_content is True and d.stamp and d.stamp.pushed_by == "member-1"
        assert s.push("shots") == []  # in sync
        s.create("deep/er/notes.txt")  # parents made
        assert (served / "partner" / "deep" / "er" / "notes.txt").read_bytes() == b""
        entry = s.stat("shots/sh010/comp.exr")
        assert entry and not entry.is_dir and entry.size == 3 and entry.modified is not None
        assert [e.name for e in s.list()] == ["deep", "shots"]  # the root folder only
        s.delete("shots")
        assert not (served / "partner" / "shots").exists() and (served / "outside.txt").exists()
        with pytest.raises(NotFound):
            s.list("shots")
        with pytest.raises(StorageError, match="is a file"):
            s.create("deep/er/notes.txt/x", folder=True)


def test_a_wrong_password_says_so(server, tmp_path):
    _, port = server
    with pytest.raises(StorageError, match="cannot sign in to ftp://127.0.0.1"):
        _storages(tmp_path, port, password="nope").storage("partner").list()
