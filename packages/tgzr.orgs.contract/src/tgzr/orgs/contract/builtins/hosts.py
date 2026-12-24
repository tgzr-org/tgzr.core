"""The ``org`` builtin's hosts (V3-D55): machines enrolled by a human login that run the
reactors declared ``placement: lan`` with tokens the org mints for them."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field
from tgzr.orgs.contract.refs import CommandRef, NoParams, NoPayload, QueryRef

__all__ = [
    "EnrollHost",
    "HostReactor",
    "HostRow",
    "enroll_host",
    "list_hosts",
    "remove_host",
]

HOST_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"


class EnrollHost(BaseModel):
    """Sent by ``POST /hosts/enroll`` (which generates the secret and shows it once)."""

    name: str = Field(pattern=HOST_NAME_PATTERN)
    secret_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


class HostRow(BaseModel):
    id: str
    name: str
    enrolled_by: str
    enrolled_at: datetime | None
    state: str  # enrolled, removed


class HostReactor(BaseModel):
    """A reactor a host runs (``GET /hosts/me/reactors``)."""

    name: str
    package: str
    version: str
    script: str


enroll_host = CommandRef[EnrollHost]("org.Host.enroll", creates=True)
remove_host = CommandRef[NoPayload]("org.Host.remove")
list_hosts = QueryRef[NoParams, list[HostRow]]("org.hosts")
