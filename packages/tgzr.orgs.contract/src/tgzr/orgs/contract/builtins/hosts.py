"""The ``org`` builtin's hosts (V3-D55): machines enrolled by a human login that run the
reactors declared ``placement: lan`` with tokens the org mints for them, and report their
DCC installs (V3-D57) so the org resolves ``dcc:*`` environments for the farm."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, field_validator
from tgzr.orgs.contract.refs import CommandRef, NoParams, NoPayload, QueryRef

__all__ = [
    "EnrollHost",
    "HostDcc",
    "HostDccRow",
    "HostDccsParams",
    "HostReactor",
    "HostRow",
    "ReportDccs",
    "enroll_host",
    "host_dccs",
    "list_hosts",
    "remove_host",
    "report_host_dccs",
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


class HostDcc(BaseModel):
    """A DCC install on a host, as the agent probed it (dcc.md ``DccProbe``)."""

    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,31}$", description="The DCC: blender, houdini...")
    version: str = Field(min_length=1, max_length=64, description="Its version, as the probe read it: 5.3.0")
    python_version: str = Field(pattern=r"^3\.\d{1,2}$", description="Its Python: 3.13")
    python_platform: str = Field(min_length=1, max_length=64, description="x86_64-unknown-linux-gnu...")
    provided: dict[str, str] = Field(
        default_factory=dict[str, str], description="Bundled distributions: name -> version"
    )


class ReportDccs(BaseModel):
    """Every DCC install of the host (the set replaces the last one), ``POST /hosts/me/dccs``."""

    dccs: list[HostDcc] = Field(default_factory=list[HostDcc], max_length=64)

    @field_validator("dccs")
    @classmethod
    def _one_per_version(cls, v: list[HostDcc]) -> list[HostDcc]:
        seen: set[tuple[str, str, str]] = set()
        out: list[HostDcc] = []
        for d in v:
            key = (d.name, d.version, d.python_platform)
            if key not in seen:  # two installs of one version: the same probe
                seen.add(key)
                out.append(d)
        return out


class HostDccsParams(BaseModel):
    dcc: str | None = Field(default=None, description="Only this DCC")


class HostDccRow(BaseModel):
    host: str
    name: str
    version: str
    python_version: str
    python_platform: str
    provided: dict[str, str]
    reported_at: datetime | None


enroll_host = CommandRef[EnrollHost]("org.Host.enroll", creates=True)
report_host_dccs = CommandRef[ReportDccs]("org.Host.report_dccs")
host_dccs = QueryRef[HostDccsParams, list[HostDccRow]]("org.host_dccs")
remove_host = CommandRef[NoPayload]("org.Host.remove")
list_hosts = QueryRef[NoParams, list[HostRow]]("org.hosts")
