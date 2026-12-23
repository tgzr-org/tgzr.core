"""Milestone 8: backups (and restore), the optional blob store."""

from __future__ import annotations

import hashlib
import shutil
import sys
from pathlib import Path

import pytest
import tgzr.orgs.modules.directory.server
from fastapi.testclient import TestClient
from org_conftest import add_member, bearer, make_org_settings, member_token
from tgzr.orgs.org.api.app import create_app
from tgzr.orgs.org.auth import system_principal
from tgzr.orgs.org.backup import backup, restore_postgres, restore_sqlite
from tgzr.orgs.org.org import Org

ADMIN = system_principal("test")


def _pg_tools_in_docker():
    """pg_dump/pg_restore matching the test server (postgres:17 from compose)."""
    if __import__("os").environ.get("TGZR_TEST_PG_TOOLS") == "host":
        return {}  # host pg_dump/pg_restore match the server (CI installs them)
    try:  # the local server from the pgserver package ships matching tools
        import pgserver

        bin_dir = Path(pgserver.__file__).parent / "pginstall" / "bin"
        if (
            not __import__("os").environ.get("TGZR_TEST_PG_URL")
            and (bin_dir / "pg_dump.exe").exists() | (bin_dir / "pg_dump").exists()
        ):
            suffix = ".exe" if (bin_dir / "pg_dump.exe").exists() else ""
            return {
                "pg_dump_command": [str(bin_dir / f"pg_dump{suffix}")],
                "pg_restore_command": [str(bin_dir / f"pg_restore{suffix}")],
            }
    except ImportError:
        pass
    if not shutil.which("docker"):
        pytest.skip("docker not available for version-matched pg tools")
    tool = [sys.executable, str(Path(__file__).parent / "fixtures" / "pg_docker_tool.py")]
    return {"pg_dump_command": [*tool, "pg_dump"], "pg_restore_command": [*tool, "pg_restore"]}


def test_backup_and_restore(org, org_settings, issuer, first_party_modules, tmp_path):
    settings = org_settings
    if settings.db_backend == "postgres":
        settings = settings.model_copy(update=_pg_tools_in_docker())
    pid = org.commands.execute(ADMIN, "directory.Person", "register", {"name": "Ada", "email": "a@x.io"}).aggregate_id
    org.catch_up()
    out = backup(settings, tmp_path / "b" / "org.bak")
    assert out.exists() and out.stat().st_size > 0
    if __import__("os").name != "nt":  # POSIX modes; Windows relies on the profile's ACL
        assert (out.stat().st_mode & 0o777) == 0o600
    # Change after the backup, then restore: the change is gone.
    org.commands.execute(ADMIN, "directory.Person", "rename", {"name": "Changed"}, pid)
    org.close()
    if settings.db_backend == "sqlite":
        restore_sqlite(out, settings.sqlite_path)
    else:
        restore_postgres(settings, out)
    n2 = Org(org_settings, modules=first_party_modules, jwks_fetch=issuer.jwks)
    try:
        assert n2.store.load(tgzr.orgs.modules.directory.server.Person, pid).name == "Ada"
        assert n2.pending_migrations() == []
    finally:
        n2.close()


@pytest.fixture
def blob_client(config, tmp_path, issuer, first_party_modules):
    settings = make_org_settings(
        config,
        tmp_path,
        blob_store="local",
        blob_dir=str(tmp_path / "blobs"),
        max_blob_bytes=4096,
        max_request_bytes=512,
    )
    n = Org(settings, modules=first_party_modules, jwks_fetch=issuer.jwks)
    n.migrate()
    add_member(n, "alice", "admin")
    with TestClient(create_app(n)) as c:
        yield c
    n.close()


def test_blob_store_round_trip_dedup_limits_and_permissions(blob_client, issuer):
    admin = bearer(issuer.token())
    data = b"%PDF-1.7 fake document" * 50  # 1100 bytes: over the 512 B API limit, under the blob limit
    r = blob_client.post("/blobs", content=data, headers={**admin, "Content-Type": "application/pdf"})
    assert r.status_code == 201, r.text
    ref = r.json()
    assert ref == {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "content_type": "application/pdf"}
    again = blob_client.post("/blobs", content=data, headers={**admin, "Content-Type": "application/pdf"})
    assert again.json() == ref  # content-addressed
    got = blob_client.get(f"/blobs/{ref['sha256']}", headers=admin)
    assert got.status_code == 200 and got.content == data and got.headers["content-type"] == "application/pdf"
    assert blob_client.get("/blobs/" + "0" * 64, headers=admin).status_code == 404
    assert blob_client.get("/blobs/../../etc/passwd", headers=admin).status_code == 404
    # Over the blob limit.
    assert blob_client.post("/blobs", content=b"x" * 5000, headers=admin).status_code == 413
    # Permissions: staff lacks org:blobs:*, whatever scopes the token carries.
    staff = bearer(
        member_token(blob_client.app.state.org, issuer, "s", "member", scope="org:blobs:read org:blobs:write")
    )
    assert blob_client.post("/blobs", content=b"x", headers=staff).status_code == 403
    assert blob_client.get(f"/blobs/{ref['sha256']}", headers=staff).status_code == 403
    assert blob_client.post("/blobs", content=b"x").status_code == 401


def test_blob_routes_refuse_clearly_by_default(client, issuer):
    """Without a blob store, both routes answer 404 problem+json that says why."""
    for r in (
        client.post("/blobs", content=b"x", headers=bearer(issuer.token())),
        client.get("/blobs/" + "0" * 64, headers=bearer(issuer.token())),
    ):
        assert r.status_code == 404
        assert r.headers["content-type"].startswith("application/problem+json")
        assert r.json()["type"].endswith("not_found")
        assert "does not store files" in r.json()["detail"]
