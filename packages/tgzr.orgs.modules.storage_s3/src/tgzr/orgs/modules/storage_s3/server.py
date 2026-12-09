"""The org side of the S3 storage type (V3-D63): the type, the STS broker, and its backend on
every member's client."""

from __future__ import annotations

import re

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from tgzr.orgs.modules.storage.contract import Credentials
from tgzr.orgs.modules.storage.server import StorageTypeProvider
from tgzr.orgs.org.modules import CommandRejected, EdgeInfo, Module, ModuleContext

from ._version import __version__
from .contract import S3, S3Config, session_policy

__all__ = ["issue", "module", "session_name"]

NICE_CLIENT = "tgzr.edge.nice_client"
BACKEND = "tgzr.edge.storage.s3"


def session_name(who: str) -> str:
    """STS's RoleSessionName for a caller (``[\\w+=,.@-]{2,64}``): the service's logs name them."""
    subject = who.rsplit("|", 1)[-1]
    return ("tgzr-" + re.sub(r"[^\w+=,.@-]", "-", subject))[:64]


def issue(config: S3Config, ctx: ModuleContext, who: str) -> Credentials:
    """Short-lived keys from STS AssumeRole, limited to the bucket and prefix."""
    sts = boto3.client(
        "sts",
        region_name=config.region,
        endpoint_url=config.endpoint_url or None,
        aws_access_key_id=config.access_key_id,
        aws_secret_access_key=ctx.secret(config.secret_access_key),
    )
    try:
        answer = sts.assume_role(
            RoleArn=config.role_arn,
            RoleSessionName=session_name(who),
            DurationSeconds=config.duration,
            Policy=session_policy(config),
        )
    except (BotoCoreError, ClientError) as e:
        raise CommandRejected(f"STS refused to issue keys for bucket {config.bucket!r}: {e}") from e
    keys = answer["Credentials"]
    return Credentials(
        values={
            "access_key_id": keys["AccessKeyId"],
            "secret_access_key": keys["SecretAccessKey"],
            "session_token": keys["SessionToken"],
        },
        expires_at=keys["Expiration"],
    )


def edge_requirements(edge: EdgeInfo) -> list[str]:
    if edge.client_name != NICE_CLIENT:
        return []
    return [f"{BACKEND}=={edge.client_version}"]


module = Module(
    namespace="storage_s3",
    version=__version__,  # the lockstep version (V3-D3)
    publisher="platform",
    org_api=">=2.1,<3",
    description="The S3 storage type, a broker issuing short-lived keys (V3-D63)",
    requires=("storage",),
    contributes={"storage.types": [StorageTypeProvider(S3, issue)]},
    edge_requirements=edge_requirements,
)
