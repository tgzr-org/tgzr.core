"""The S3 backend (V3-D63) against moto's S3, with keys as the org issues them."""

from __future__ import annotations

from pathlib import Path

import boto3
import pytest
from moto import mock_aws
from tgzr.edge.storage.s3 import S3Backend
from tgzr.libs.storage import NotFound, load_backends
from tgzr.libs.storage.testing import FakeOrg, row
from tgzr.orgs.modules.storage.contract import Credentials

KEYS = Credentials(values={"access_key_id": "AKIA", "secret_access_key": "s", "session_token": "t"})
CONFIG = {
    "bucket": "studio",
    "prefix": "/partner/",
    "region": "us-east-1",
    "access_key_id": "AKIAORG",
    "secret_access_key": "s3-key",
    "role_arn": "arn:aws:iam::123456789012:role/tgzr",
}


@pytest.fixture
def bucket(monkeypatch):
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="studio")
        s3.put_object(Bucket="studio", Key="partner/shots/sh010/comp.exr", Body=b"exr")
        s3.put_object(Bucket="studio", Key="outside.txt", Body=b"not in the storage")
        yield s3


def _keys(s3) -> list[str]:
    return sorted(o["Key"] for o in s3.list_objects_v2(Bucket="studio").get("Contents", []))


def test_the_backend_is_installed():
    backends, _ = load_backends()
    assert backends["s3"] is S3Backend


def test_pull_push_create_delete(bucket, tmp_path: Path):
    storages = FakeOrg([row("partner", "s3", CONFIG)], credentials=KEYS).storages(tmp_path / "cfg", {"s3": S3Backend})
    storages.config.set_local_root("partner", str(tmp_path / "local"))
    local = tmp_path / "local"
    with storages.storage("partner") as s:
        assert s.pull("shots") == ["shots/sh010/comp.exr"]
        assert (local / "shots" / "sh010" / "comp.exr").read_bytes() == b"exr"
        (local / "shots" / "sh020" / "plates").mkdir(parents=True)
        (local / "shots" / "sh020" / "comp.exr").write_bytes(b"new")
        assert s.push("shots/sh020") == ["shots/sh020/comp.exr"]
        s.create("notes.txt")
        entry = s.stat("shots/sh020/comp.exr")
        assert entry and not entry.is_dir and entry.size == 3
        assert s.stat("shots/sh020/plates").is_dir  # an empty folder: its marker
        assert [(e.name, e.is_dir) for e in s.list("shots/sh020")] == [("comp.exr", False), ("plates", True)]
        assert [e.name for e in s.list()] == ["notes.txt", "shots"]
        s.delete("shots")
        assert _keys(bucket) == ["outside.txt", "partner/notes.txt"]
        with pytest.raises(NotFound):
            s.list("shots")
        assert s.stat("nope") is None


def test_pushes_are_stamped_by_s3(bucket, tmp_path: Path, monkeypatch):
    """S3's own SHA-256 checksum, the pusher and the time as metadata; a multipart upload's
    composite checksum compares with the local file split the same way."""
    import tgzr.edge.storage.s3 as s3_backend
    from boto3.s3.transfer import TransferConfig

    part = 5 * 1024 * 1024  # S3's smallest part
    monkeypatch.setattr(s3_backend, "PART", part)
    monkeypatch.setattr(s3_backend, "TRANSFER", TransferConfig(multipart_threshold=part, multipart_chunksize=part))
    storages = FakeOrg([row("partner", "s3", CONFIG)], credentials=KEYS).storages(tmp_path / "cfg", {"s3": S3Backend})
    storages.config.set_local_root("partner", str(tmp_path / "local"))
    local = tmp_path / "local"
    (local / "big").mkdir(parents=True)
    (local / "big" / "small.exr").write_bytes(b"small")
    (local / "big" / "large.exr").write_bytes(bytes(range(256)) * (12 * 4096))  # 12 MiB: 3 parts
    with storages.storage("partner") as s:
        assert s.push("big") == ["big/large.exr", "big/small.exr"]
        for name in ("small.exr", "large.exr"):
            d = s.details(f"big/{name}")
            assert d.stamp is not None and d.stamp.pushed_by == "member-1", name
            assert d.same_content is True and d.status == "in_sync", name
        assert s.details("big/large.exr").stamp.hash != s.backend.content_hash(local / "big" / "small.exr")
        bucket.put_object(Bucket="studio", Key="partner/big/small.exr", Body=b"by another tool")
        assert s.details("big/small.exr").stamp is None  # no checksum asked: no stamp
