"""The S3 storage type's contract (V3-D63): importable without the org, used by its backend.

The org is a broker: it keeps a long-lived key (in an org secret) allowed to assume one role,
and gives each caller granted on the storage (``storage:use``) short-lived keys from STS
AssumeRole, limited by a session policy to the storage's bucket and prefix. Clients never see
the long-lived key. A service without STS needs its own type (one way per type).
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from tgzr.orgs.contract import SecretRef
from tgzr.orgs.modules.storage.contract import StorageType

__all__ = ["S3", "S3Config", "session_policy"]


class S3Config(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bucket: str = Field(min_length=3, max_length=63)
    prefix: str = Field(default="", description="The storage's folder in the bucket (empty: the whole bucket)")
    region: str = Field(default="us-east-1", min_length=1)
    endpoint_url: str | None = Field(
        default=None, description="An S3-compatible service's URL (its STS too); empty for AWS"
    )
    access_key_id: str = Field(min_length=1, description="The org's long-lived key, allowed to assume role_arn")
    secret_access_key: SecretRef = Field(description="The org secret holding that key's secret")
    role_arn: str = Field(min_length=1, description="The role the org assumes for callers")
    duration: int = Field(default=3600, ge=900, le=43200, description="Seconds the issued keys last")

    @property
    def key_prefix(self) -> str:
        """The prefix of the storage's object keys, without slashes around it."""
        return self.prefix.strip("/")


S3 = StorageType(
    name="s3",
    title="S3",
    config=S3Config,
    description="A bucket (or a folder of one) on S3 or a compatible service with STS; short-lived keys per caller",
)


def session_policy(config: S3Config) -> str:
    """The session policy limiting issued keys to the storage's bucket and prefix."""
    bucket = f"arn:aws:s3:::{config.bucket}"
    prefix = config.key_prefix
    listing: dict[str, Any] = {"Effect": "Allow", "Action": ["s3:ListBucket"], "Resource": bucket}
    if prefix:
        listing["Condition"] = {"StringLike": {"s3:prefix": [prefix, f"{prefix}/*"]}}
    objects = {
        "Effect": "Allow",
        "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
        "Resource": f"{bucket}/{prefix}/*" if prefix else f"{bucket}/*",
    }
    return json.dumps({"Version": "2012-10-17", "Statement": [listing, objects]})
