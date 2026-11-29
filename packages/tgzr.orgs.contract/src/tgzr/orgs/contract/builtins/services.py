"""The ``org`` builtin's service principals (V3-D12): reactors and integrations
authenticating with OAuth client credentials at the org's IdP."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator
from tgzr.orgs.contract.refs import CommandRef, NoParams, NoPayload, QueryRef

__all__ = [
    "IssueCredential",
    "RegisterService",
    "RotateService",
    "ServiceRow",
    "SetServiceRoles",
    "issue_credential",
    "list_services",
    "register_service",
    "remove_service",
    "rotate_service",
    "set_service_roles",
]


def _split(value: object) -> object:
    # API callers may send "a, b" as well as a list.
    if isinstance(value, str):
        return [v for v in value.replace(",", " ").split() if v]
    return value


class RegisterService(BaseModel):
    name: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9][A-Za-z0-9._ -]*$")
    description: str = Field(default="", max_length=1000)
    issuer: str = Field(min_length=1, max_length=500, description="The IdP issuing the service's tokens")
    client_id: str = Field(min_length=1, max_length=255)
    subject: str | None = Field(default=None, max_length=255, description="The tokens' 'sub' (default: client_id)")
    roles: list[str] = Field(default_factory=list[str])

    _split_roles = field_validator("roles", mode="before")(_split)


class SetServiceRoles(BaseModel):
    roles: list[str]

    _split_roles = field_validator("roles", mode="before")(_split)


class RotateService(BaseModel):
    client_id: str = Field(min_length=1, max_length=255, description="The client id after rotation (often unchanged)")


class IssueCredential(BaseModel):
    """A credential issued by the org (V3-D55): the SHA-256 of a secret the caller generated
    and showed once. A new one replaces the previous (rotation)."""

    secret_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


class ServiceRow(BaseModel):
    id: str
    name: str
    description: str
    issuer: str
    client_id: str
    subject: str
    roles: list[str]
    state: str
    rotated_at: str | None = None
    org_issued: bool = False  # its credential was issued by the org (V3-D55), not an IdP client


register_service = CommandRef[RegisterService]("org.Service.register", creates=True)
set_service_roles = CommandRef[SetServiceRoles]("org.Service.set_roles")
rotate_service = CommandRef[RotateService]("org.Service.rotate")
issue_credential = CommandRef[IssueCredential]("org.Service.issue_credential")
remove_service = CommandRef[NoPayload]("org.Service.remove")
list_services = QueryRef[NoParams, list[ServiceRow]]("org.services")
