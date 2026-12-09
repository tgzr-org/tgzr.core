"""The S3 storage type on the org (V3-D63): a broker giving short-lived keys from STS, limited
by a session policy to the bucket and prefix, to members granted on the storage."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from moto import mock_aws
from org_conftest import *  # noqa: F403 - the org fixtures (org, issuer...)
from org_conftest import member_token
from tgzr.orgs.modules.storage.contract import member_names, storage_object
from tgzr.orgs.modules.storage.server import module as storage_module
from tgzr.orgs.modules.storage_s3.contract import S3Config, session_policy
from tgzr.orgs.modules.storage_s3.server import module as s3_module
from tgzr.orgs.modules.storage_s3.server import session_name
from tgzr.orgs.org.auth import Forbidden, system_principal

A = system_principal("test")
CONFIG = {
    "bucket": "studio",
    "prefix": "partner",
    "access_key_id": "AKIAORG",
    "secret_access_key": "s3-key",
    "role_arn": "arn:aws:iam::123456789012:role/tgzr",
    "duration": 900,
}


@pytest.fixture
def first_party_modules():
    return [storage_module, s3_module]


def test_granted_members_get_short_lived_keys(org, issuer, monkeypatch):
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    org.seed_access()
    admin = org.authenticator.authenticate(member_token(org, issuer, "alice", "admin"))
    ben = org.authenticator.authenticate(member_token(org, issuer, "ben", "member"))
    org.catch_up()
    org.commands.execute(admin, "secrets.Secret", "create", {"name": "s3-key", "value": "long-lived"})
    org.catch_up()
    create = {"name": "renders", "type": "s3", "config": CONFIG}
    sid = org.commands.execute(admin, "storage.Storage", "create", create).aggregate_id
    org.catch_up()
    with pytest.raises(Forbidden):
        org.queries.run(ben, "storage", "credentials", {"name": "renders"})
    grant = {"object": storage_object(sid), "relation": "user", "subject": "org:self#member"}
    org.commands.execute(A, "access.Tuple", "grant", grant)
    org.catch_up()
    with mock_aws():
        creds = org.queries.run(ben, "storage", "credentials", {"name": "renders"})
    assert set(creds.values) == {"access_key_id", "secret_access_key", "session_token"}
    assert "long-lived" not in creds.values.values() and creds.values["access_key_id"] != "AKIAORG"
    assert creds.expires_at is not None
    assert creds.expires_at - datetime.now(UTC) <= timedelta(seconds=900 + 5)


def test_the_session_policy_limits_keys_to_the_prefix():
    config = S3Config.model_validate(CONFIG)
    listing, objects = json.loads(session_policy(config))["Statement"]
    assert listing["Resource"] == "arn:aws:s3:::studio"
    assert listing["Condition"] == {"StringLike": {"s3:prefix": ["partner", "partner/*"]}}
    assert objects["Resource"] == "arn:aws:s3:::studio/partner/*"
    whole = S3Config.model_validate({**CONFIG, "prefix": ""})
    listing, objects = json.loads(session_policy(whole))["Statement"]
    assert "Condition" not in listing and objects["Resource"] == "arn:aws:s3:::studio/*"


def test_sessions_are_named_after_the_caller():
    assert session_name("https://id.example|ben smith") == "tgzr-ben-smith"
    assert len(session_name("x|" + "a" * 200)) == 64


@pytest.fixture
def moto_endpoint(monkeypatch):
    """moto's S3 and STS over HTTP, as a local service (``endpoint_url``)."""
    import urllib.request

    from moto.server import ThreadedMotoServer

    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
    server.start()
    host, port = server.get_host_and_port()
    url = f"http://{host}:{port}"
    yield url
    urllib.request.urlopen(urllib.request.Request(f"{url}/moto-api/reset", method="POST"))  # moto's state is global
    server.stop()


def test_a_client_pushes_and_pulls_through_an_endpoint(org, issuer, client, moto_endpoint, tmp_path):
    """End to end over HTTP: the org's STS call and the client's S3 calls go to endpoint_url."""
    import boto3
    from tgzr.edge.storage.s3 import S3Backend
    from tgzr.libs.storage import MemorySecrets, Storages
    from tgzr.orgs.connect import OrgSession, StaticToken

    keys = {"aws_access_key_id": "AKIAORG", "aws_secret_access_key": "long-lived", "region_name": "us-east-1"}
    bucket = boto3.client("s3", endpoint_url=moto_endpoint, **keys)
    bucket.create_bucket(Bucket="studio")
    org.seed_access()
    admin = org.authenticator.authenticate(member_token(org, issuer, "alice", "admin"))
    member_token(org, issuer, "ben", "member")
    org.catch_up()
    org.commands.execute(admin, "secrets.Secret", "create", {"name": "s3-key", "value": "long-lived"})
    org.catch_up()
    config = {**CONFIG, "endpoint_url": moto_endpoint}
    sid = org.commands.execute(admin, "storage.Storage", "create", {"name": "renders", "type": "s3", "config": config})
    grant = {"object": storage_object(sid.aggregate_id), "relation": "user", "subject": "org:self#member"}
    org.commands.execute(A, "access.Tuple", "grant", grant)
    org.catch_up()

    session = OrgSession("http://testserver", StaticToken(issuer.token(sub="ben")), client)
    storages = Storages(session.org_url, tmp_path / "cfg", session, backends={"s3": S3Backend}, secrets=MemorySecrets())
    local = tmp_path / "local"
    storages.config.set_local_root("renders", str(local))
    (local / "shots" / "sh010").mkdir(parents=True)
    (local / "shots" / "sh010" / "comp.exr").write_bytes(b"exr")
    with storages.storage("renders") as s:
        assert s.push("shots") == ["shots/sh010/comp.exr"]
        issued = s.backend.credentials.values
        assert issued["access_key_id"] != "AKIAORG" and issued["session_token"]  # STS keys, not the org's
        keys_in_bucket = [o["Key"] for o in bucket.list_objects_v2(Bucket="studio")["Contents"]]
        assert keys_in_bucket == ["partner/shots/", "partner/shots/sh010/", "partner/shots/sh010/comp.exr"]
        (local / "shots" / "sh010" / "comp.exr").unlink()
        assert s.pull("shots") == ["shots/sh010/comp.exr"]
        assert [(i.name, i.state) for i in s.browse("shots/sh010")] == [("comp.exr", "in_sync")]
        stamp = s.details("shots/sh010/comp.exr").stamp
        assert stamp is not None and stamp.pushed_by == s.member_id  # the member, by id
        names = s.storages.session.query(member_names, {"ids": [s.member_id, "nobody"]})
        assert list(names) == [s.member_id] and names[s.member_id]  # a name, for the UI only
    assert (local / "shots" / "sh010" / "comp.exr").read_bytes() == b"exr"
