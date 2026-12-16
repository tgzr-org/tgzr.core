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


@pytest.fixture
def org_settings(config, tmp_path):
    return make_org_settings(config, tmp_path, blob_store="local", blob_dir=str(tmp_path / "blobs"))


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
