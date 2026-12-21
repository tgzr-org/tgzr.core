"""The shared S3 helpers against moto's S3."""

from __future__ import annotations

import pytest
from moto import mock_aws
from tgzr.libs.s3 import S3Error, call, client

KEYS = {"access_key_id": "testing", "secret_access_key": "testing", "region": "us-east-1"}


@pytest.fixture
def s3():
    with mock_aws():
        s3 = client("s3", **KEYS)
        s3.create_bucket(Bucket="studio")
        yield s3


def test_a_call_gives_the_answer(s3):
    call("write", s3.put_object, Bucket="studio", Key="a", Body=b"hello")
    assert call("read", s3.get_object, Bucket="studio", Key="a")["Body"].read() == b"hello"


def test_a_missing_object_is_told_apart(s3):
    with pytest.raises(S3Error) as found:
        call("read 'a'", s3.head_object, Bucket="studio", Key="a")
    assert found.value.missing and not found.value.denied
    assert str(found.value).startswith("S3 could not read 'a': ")
    assert found.value.what == "read 'a'"


def test_a_missing_bucket_is_missing(s3):
    with pytest.raises(S3Error) as found:
        call("check the bucket", s3.head_bucket, Bucket="nowhere")
    assert found.value.missing


def test_a_network_error_has_no_code():
    s3 = client("s3", endpoint_url="http://127.0.0.1:1", **KEYS)  # nothing listens there
    with pytest.raises(S3Error) as found:
        call("list", s3.list_objects_v2, Bucket="studio")
    assert found.value.code == "" and not found.value.missing and not found.value.denied
