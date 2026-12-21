"""The org's blobs in an S3 bucket (V3-D47), against moto's S3."""

from __future__ import annotations

import hashlib
import sys

import pytest
from fastapi.testclient import TestClient
from moto import mock_aws
from org_conftest import add_member, bearer, make_org_settings
from tgzr.libs.s3 import client
from tgzr.orgs.org.api.app import create_app
from tgzr.orgs.org.blobs import BlobStoreUnavailable, BlobTooLarge
from tgzr.orgs.org.blobs_s3 import S3BlobStore
from tgzr.orgs.org.org import Org, OrgError

KEYS = {"access_key_id": "k", "secret_access_key": "s", "region": "us-east-1"}


@pytest.fixture
def s3():
    with mock_aws():
        s3 = client("s3", **KEYS)
        s3.create_bucket(Bucket="org-blobs")
        yield s3


@pytest.fixture
def store(s3, tmp_path):
    return S3BlobStore(bucket="org-blobs", max_bytes=1024, tmp_root=tmp_path, key_prefix="acme/", **KEYS)


def put(store, data: bytes, content_type: str = "text/plain"):
    w = store.begin()
    w.write(data)
    return w.commit(content_type)


def test_write_read_delete(store, s3, tmp_path):
    ref = put(store, b"hello", "text/markdown")
    assert ref.sha256 == hashlib.sha256(b"hello").hexdigest() and ref.size == 5
    key = f"acme/{ref.sha256[:2]}/{ref.sha256[2:4]}/{ref.sha256}"
    assert [o["Key"] for o in s3.list_objects_v2(Bucket="org-blobs")["Contents"]] == [key]  # no metadata file
    found = store.open(ref.sha256)
    assert found is not None
    with found[0] as f:
        assert f.read() == b"hello"
    assert found[1] == ref  # the content type kept by the object
    assert not list((tmp_path / "tmp").iterdir())  # the upload's temp file is gone
    assert store.delete(ref.sha256) is True
    assert store.open(ref.sha256) is None
    assert store.delete(ref.sha256) is False
    assert store.delete("not-a-sha") is False and store.open("../etc/passwd") is None


def test_the_same_bytes_are_sent_once(store, s3):
    first = put(store, b"same")
    modified = s3.head_object(Bucket="org-blobs", Key=store.key(first.sha256))["LastModified"]
    assert put(store, b"same") == first
    assert s3.head_object(Bucket="org-blobs", Key=store.key(first.sha256))["LastModified"] == modified


def test_too_large_and_abort_leave_nothing(store, s3, tmp_path):
    w = store.begin()
    with pytest.raises(BlobTooLarge):
        w.write(b"x" * 2000)
    store.begin().abort()
    assert not list((tmp_path / "tmp").iterdir())
    assert s3.list_objects_v2(Bucket="org-blobs").get("KeyCount") == 0


def test_an_unreachable_bucket_is_told(store, s3):
    put_ref = put(store, b"kept")
    s3.delete_object(Bucket="org-blobs", Key=store.key(put_ref.sha256))
    s3.delete_bucket(Bucket="org-blobs")
    with pytest.raises(BlobStoreUnavailable, match="could not"):
        store.check()
    with pytest.raises(BlobStoreUnavailable):
        put(store, b"new")


# -- the org ----------------------------------------------------------------------------------


def s3_settings(config, tmp_path, **overrides):
    values = dict(
        blob_store="s3",
        blob_dir=str(tmp_path / "blobs"),
        blob_s3_bucket="org-blobs",
        blob_s3_region="us-east-1",
        blob_s3_access_key_id="k",
        blob_s3_secret_access_key="s",
        max_blob_bytes=4096,
    )
    values.update(overrides)
    return make_org_settings(config, tmp_path, **values)


def test_the_org_refuses_to_start_without_its_settings(config, tmp_path, s3, first_party_modules):
    settings = s3_settings(config, tmp_path, blob_s3_bucket="", blob_s3_secret_access_key=None)
    with pytest.raises(OrgError, match="BLOB_S3_BUCKET, secrets/blob_s3_secret_access_key"):
        Org(settings, modules=first_party_modules)


def test_the_org_refuses_to_start_without_its_bucket(config, tmp_path, s3, first_party_modules):
    with pytest.raises(OrgError, match="reach the bucket 'elsewhere'"):
        Org(s3_settings(config, tmp_path, blob_s3_bucket="elsewhere"), modules=first_party_modules)


def test_the_org_names_the_extra_when_it_is_missing(config, tmp_path, s3, first_party_modules, monkeypatch):
    monkeypatch.setitem(sys.modules, "tgzr.orgs.org.blobs_s3", None)  # as if tgzr.libs.s3 were not installed
    with pytest.raises(OrgError, match=r"install tgzr.orgs.org\[s3\]"):
        Org(s3_settings(config, tmp_path), modules=first_party_modules)


def test_blobs_through_the_api_and_a_lost_bucket(config, tmp_path, s3, issuer, first_party_modules):
    org = Org(s3_settings(config, tmp_path), modules=first_party_modules, jwks_fetch=issuer.jwks)
    org.migrate()
    add_member(org, "alice", "admin")
    admin = bearer(issuer.token())
    try:
        with TestClient(create_app(org)) as c:
            data = b"%PDF-1.7 fake" * 20
            r = c.post("/blobs", content=data, headers={**admin, "Content-Type": "application/pdf"})
            assert r.status_code == 201, r.text
            sha = r.json()["sha256"]
            got = c.get(f"/blobs/{sha}", headers=admin)
            assert got.status_code == 200 and got.content == data
            assert got.headers["content-type"] == "application/pdf"
            assert got.headers["content-security-policy"] == "sandbox"
            assert c.get("/blobs/" + "0" * 64, headers=admin).status_code == 404
            assert c.post("/blobs", content=b"x" * 5000, headers=admin).status_code == 413

            for obj in s3.list_objects_v2(Bucket="org-blobs")["Contents"]:
                s3.delete_object(Bucket="org-blobs", Key=obj["Key"])
            s3.delete_bucket(Bucket="org-blobs")
            lost = c.get(f"/blobs/{sha}", headers=admin)
            assert lost.status_code == 503 and "S3 could not read the blob" in lost.text
            assert c.post("/blobs", content=b"new", headers=admin).status_code == 503
    finally:
        org.close()
