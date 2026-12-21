"""The boto3 code shared by tgzr's S3 users (V3-D47, V3-D63).

- ``tgzr.orgs.org[s3]``: the org's S3 blob store;
- ``tgzr.orgs.modules.storage_s3``: the STS broker issuing a storage's short-lived keys;
- ``tgzr.edge.storage.s3``: the S3 storage backend on clients.

Each builds its clients with :func:`client` and calls them through :func:`call`, which turns
boto3's errors into an :class:`S3Error` saying what failed::

    from tgzr.libs.s3 import S3Error, call, client

    s3 = client("s3", endpoint_url=url, region=region, access_key_id=key_id, secret_access_key=secret)
    try:
        head = call("read the blob", s3.head_object, Bucket=bucket, Key=key)
    except S3Error as e:
        if e.missing: ...
        if e.denied: ...

Nothing here knows about storages or blobs: their code keeps its own messages.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import boto3
from boto3.exceptions import Boto3Error
from botocore.exceptions import BotoCoreError, ClientError

from ._version import __version__ as __version__

__all__ = ["S3Error", "call", "client"]

_MISSING = ("404", "NoSuchKey", "NotFound", "NoSuchBucket")
_DENIED = ("403", "AccessDenied", "Forbidden", "InvalidAccessKeyId", "SignatureDoesNotMatch")


class S3Error(Exception):
    """An S3 (or STS) call that failed: ``what`` was being done, ``cause`` is boto3's message,
    ``code`` the service's error code ("" for a network or configuration error)."""

    def __init__(self, what: str, cause: str, code: str = "") -> None:
        super().__init__(f"S3 could not {what}: {cause}")
        self.what = what
        self.cause = cause
        self.code = code

    @property
    def missing(self) -> bool:
        """The object (or bucket) does not exist."""
        return self.code in _MISSING

    @property
    def denied(self) -> bool:
        """The keys do not allow it (or are not valid)."""
        return self.code in _DENIED


def client(
    service: str,
    *,
    access_key_id: str,
    secret_access_key: str,
    session_token: str | None = None,
    endpoint_url: str = "",
    region: str = "",
) -> Any:
    """A boto3 client of ``service`` ("s3", "sts"...) with these keys. ``endpoint_url``: any
    S3-compatible service ("": AWS); ``region``: "" for the service's default."""
    return boto3.client(
        service,
        region_name=region or None,
        endpoint_url=endpoint_url or None,
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_access_key,
        aws_session_token=session_token,
    )


def call(what: str, fn: Callable[..., Any], **kw: Any) -> Any:
    """``fn(**kw)``; a boto3 error raises :class:`S3Error` naming ``what``."""
    try:
        return fn(**kw)
    except ClientError as e:
        code = str(e.response.get("Error", {}).get("Code", ""))
        raise S3Error(what, str(e), code) from e
    except (BotoCoreError, Boto3Error) as e:  # Boto3Error: a failed upload_file or download_file
        raise S3Error(what, str(e)) from e
