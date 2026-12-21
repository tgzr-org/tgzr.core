"""Blob purposes and links (V3-D79): upload for a place, read through the links, release."""

from __future__ import annotations

import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.tasks.server
from org_conftest import ISSUER, bearer, make_org_settings, member_token
from tgzr.orgs.org.auth import system_principal
from tgzr.orgs.org.modules import BlobPurpose, Module, ModuleDefinitionError
from tgzr.orgs.org.modules.context import OwnershipError

A = system_principal("test")

blobtest = Module(
    namespace="blobtest",
    version="1.0.0",
    publisher="platform",
    permissions={"blobtest:write": {"entity": "contributor"}, "blobtest:read": {"entity": "viewer"}},
    blob_purposes={"files": BlobPurpose(write="blobtest:write", read="blobtest:read")},
)


@pytest.fixture(params=["local", "s3"])
def org_settings(request, config, tmp_path):
    """Each test on the local store and on an S3 bucket (moto, V3-D47)."""
    if request.param == "local":
        yield make_org_settings(config, tmp_path, blob_store="local", blob_dir=str(tmp_path / "blobs"))
        return
    from moto import mock_aws
    from tgzr.libs.s3 import client

    with mock_aws():
        client("s3", access_key_id="k", secret_access_key="s", region="us-east-1").create_bucket(Bucket="org-blobs")
        yield make_org_settings(
            config,
            tmp_path,
            blob_store="s3",
            blob_dir=str(tmp_path / "blobs"),
            blob_s3_bucket="org-blobs",
            blob_s3_region="us-east-1",
            blob_s3_key_prefix="acme",
            blob_s3_access_key_id="k",
            blob_s3_secret_access_key="s",
        )


@pytest.fixture
def first_party_modules():
    return [tgzr.orgs.modules.directory.server.module, tgzr.orgs.modules.tasks.server.module, blobtest]


def subject(sub: str) -> str:
    return f"user:{ISSUER}|{sub}"


@pytest.fixture
def place(org, issuer):
    """P1, where bob contributes and carol views; dan has nothing."""
    org.seed_entity_types()
    org.seed_access()
    p1 = org.commands.execute(A, "entities.Entity", "create", {"type": "project", "code": "P1"}).aggregate_id
    p2 = org.commands.execute(A, "entities.Entity", "create", {"type": "project", "code": "P2"}).aggregate_id
    toks = {s: bearer(member_token(org, issuer, s, "member")) for s in ("bob", "carol", "dan")}
    for obj, rel, who in ((p1, "contributor", "bob"), (p1, "viewer", "carol")):
        org.commands.execute(
            A, "access.Tuple", "grant", {"object": f"entity:{obj}", "relation": rel, "subject": subject(who)}
        )
    org.catch_up()
    return {"p1": f"entity:{p1}", "p2": f"entity:{p2}", **toks}


def upload(client, headers, data=b"img", where=None):
    params = {"for": where} if where else None
    return client.post("/blobs", content=data, headers={**headers, "content-type": "image/png"}, params=params)


def test_module_rejects_a_bad_purpose():
    with pytest.raises(ModuleDefinitionError, match="blob purpose"):
        Module(namespace="bad", version="1.0.0", publisher="t", blob_purposes={"Files!": BlobPurpose("a", "b")})


def test_upload_for_a_place_then_read_through_the_link(client, place):
    r = upload(client, place["bob"], where=f"blobtest.files@{place['p1']}")
    assert r.status_code == 201, r.text
    sha = r.json()["sha256"]
    for who, status in (("bob", 200), ("carol", 200), ("dan", 403)):
        assert client.get(f"/blobs/{sha}", headers=place[who]).status_code == status, who
    got = client.get(f"/blobs/{sha}", headers=place["bob"])
    assert got.content == b"img" and got.headers["content-security-policy"] == "sandbox"


def test_upload_needs_the_write_permission_on_the_object(client, place):
    assert upload(client, place["carol"], where=f"blobtest.files@{place['p1']}").status_code == 403  # a viewer
    assert upload(client, place["bob"], where=f"blobtest.files@{place['p2']}").status_code == 403  # elsewhere
    assert upload(client, place["bob"]).status_code == 403  # no purpose: org:blobs:write
    r = upload(client, place["bob"], where="nope.files@entity:1")
    assert r.status_code == 422 and "blobtest.files" in r.text


def test_release_deletes_the_blob_with_its_last_link(org, client, place):
    sha = upload(client, place["bob"], where=f"blobtest.files@{place['p1']}").json()["sha256"]
    ctx = org.commands.module_context("blobtest")
    ctx.link_blob(sha, "blobtest.files", place["p2"])
    assert sorted(org.blob_links.links(sha)) == sorted(
        [("blobtest.files", place["p1"]), ("blobtest.files", place["p2"])]
    )
    assert ctx.release_blob(sha, "blobtest.files", place["p1"]) is False  # still linked to P2
    assert client.get(f"/blobs/{sha}", headers=place["carol"]).status_code == 403  # carol sees P1 only
    assert ctx.release_blob(sha, "blobtest.files", place["p2"]) is True
    assert org.blobs.open(sha) is None


def test_a_module_uses_its_own_purposes_only(org):
    ctx = org.commands.module_context("tasks")
    with pytest.raises(OwnershipError):
        ctx.release_blob("0" * 64, "blobtest.files", "entity:1")


def test_admins_keep_org_wide_access(client, place, issuer):
    sha = upload(client, place["bob"], where=f"blobtest.files@{place['p1']}").json()["sha256"]
    alice = bearer(issuer.token())
    assert client.get(f"/blobs/{sha}", headers=alice).status_code == 200
    assert upload(client, alice, data=b"other").status_code == 201


def test_connect_session_puts_and_gets_blobs(live_org, org, place, issuer):
    from tgzr.orgs.connect import OrgSession, StaticToken
    from tgzr.orgs.contract import ProblemError

    bob = OrgSession(live_org, StaticToken(issuer.token("bob")))
    ref = bob.put_blob(b"png!", "image/png", purpose="blobtest.files", obj=place["p1"])
    assert bob.get_blob(ref["sha256"]) == b"png!"
    with pytest.raises(ProblemError):
        bob.put_blob(b"x", "image/png")  # no purpose: org:blobs:write


def q(client, headers, name, params=None):
    return client.post("/queries", json={"query": f"org.{name}", "params": params or {}}, headers=headers)


def test_blob_views_show_the_store_and_the_links(org, client, place, issuer):
    """The Blobs pages' queries (org.blob_store, org.blob_links): org:blobs:read only."""
    r1 = upload(client, place["bob"], data=b"one", where=f"blobtest.files@{place['p1']}")
    assert r1.status_code == 201, r1.text
    one = r1.json()["sha256"]
    two = upload(client, place["bob"], data=b"two!", where=f"blobtest.files@{place['p1']}").json()["sha256"]
    org.commands.module_context("blobtest").link_blob(one, "blobtest.files", place["p2"])  # no size: shown later
    assert q(client, place["bob"], "blob_store").status_code == 403
    alice = bearer(issuer.token())
    info = q(client, alice, "blob_store").json()["result"]
    assert info["backend"] == org.settings.blob_store and info["reachable"] and info["error"] == ""
    assert "secret" not in str(info["settings"]).lower() and '"s"' not in str(info)
    assert (info["links"], info["blobs"], info["bytes"]) == (3, 2, 7)
    (files,) = info["purposes"]
    assert files["purpose"] == "blobtest.files" and files["declared"] and files["read"] == "blobtest:read"
    assert (files["links"], files["blobs"], files["unknown_sizes"]) == (3, 2, 1)

    page = q(client, alice, "blob_links", {"limit": 2}).json()["result"]
    assert page["total"] == 3 and len(page["rows"]) == 2
    assert page["rows"][0]["sha256"] == one and page["rows"][0]["uploader"] == "module"  # newest first
    assert page["rows"][1]["uploader_name"] == "bob" and page["rows"][1]["content_type"] == "image/png"
    assert page["rows"][0]["size"] == 3  # read from the store, then kept
    info = q(client, alice, "blob_store").json()["result"]
    assert info["purposes"][0]["unknown_sizes"] == 0
    by_sha = q(client, alice, "blob_links", {"text": two[:8]}).json()["result"]
    assert [r["object"] for r in by_sha["rows"]] == [place["p1"]]
    by_object = q(client, alice, "blob_links", {"text": place["p2"]}).json()["result"]
    assert [r["sha256"] for r in by_object["rows"]] == [one]
    assert q(client, alice, "blob_links", {"purpose": "other.x"}).json()["result"] == {"total": 0, "rows": []}
