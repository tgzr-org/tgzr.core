"""The FTP storage type's contract (V3-D63): importable without the org, used by its backend.

FTP has no short-lived credentials: the org gives the password itself to members granted on
the storage (``storage:use``), from the org secret the configuration names.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field
from tgzr.orgs.contract import SecretRef
from tgzr.orgs.modules.storage.contract import StorageType

__all__ = ["FTP", "FtpConfig"]


class FtpConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = Field(min_length=1, description="The server's host name")
    port: int = Field(default=21, ge=1, le=65535)
    root: str = Field(default="/", description="The storage's folder on the server")
    tls: bool = Field(default=True, description="FTPS (explicit TLS); off only on a trusted network")
    user: str = Field(min_length=1, description="The account's user name")
    password: SecretRef = Field(description="The org secret holding the account's password")


FTP = StorageType(
    name="ftp",
    title="FTP",
    config=FtpConfig,
    description="A folder on an FTP server (FTPS by default); one account the org shares with those granted",
)
