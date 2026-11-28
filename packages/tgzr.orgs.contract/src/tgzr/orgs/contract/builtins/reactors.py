"""The ``org`` builtin's reactor declarations (headless-and-farm.md "Running reactors").

tgzr controls, deployment tools execute: the org records which reactors run
for it (package, version, publisher, placement, the service they act as) and
their health (heartbeats: a plain table, not events); ``tgzr.orgs.org reactors
export`` writes compose, systemd or WinSW definitions to run them.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field
from tgzr.orgs.contract.refs import CommandRef, NoParams, NoPayload, QueryRef

__all__ = [
    "DeclareReactor",
    "Placement",
    "ReactorHeartbeat",
    "ReactorRow",
    "UpdateReactor",
    "declare_reactor",
    "list_reactors",
    "remove_reactor",
    "update_reactor",
]

Placement = Literal["lan", "org", "external"]

NAME_PATTERN = r"^[a-z][a-z0-9_-]{0,63}$"


class DeclareReactor(BaseModel):
    name: str = Field(pattern=NAME_PATTERN, description="Unique in the org: the heartbeat URL's name")
    package: str = Field(min_length=1, max_length=200, description="The reactor's distribution")
    version: str = Field(default="", max_length=64, description="The version to run (empty: the newest)")
    publisher: str = Field(min_length=1, max_length=200, description="One of the org's accepted publishers")
    placement: Placement = Field(
        default="external",
        description="lan: a studio machine's agent; org: next to the org; external: your infrastructure",
    )
    service_id: str = Field(min_length=1, description="The org.Service it acts as (its client credentials)")
    script: str = Field(default="", max_length=200, description="Its console script (default: the package name)")


class UpdateReactor(BaseModel):
    version: str = Field(default="", max_length=64)
    placement: Placement | None = None


class ReactorHeartbeat(BaseModel):
    """``POST /admin/reactors/{name}/heartbeat``, every 30 s, by the reactor's service."""

    position: int = Field(ge=0, description="The last event position the reactor handled")
    version: str = Field(default="", max_length=64, description="The version actually running")


class ReactorRow(BaseModel):
    id: str
    name: str
    package: str
    version: str
    publisher: str
    placement: Placement
    service_id: str
    script: str
    state: str  # declared, removed
    running_version: str | None = None
    position: int | None = None
    behind: int | None = None  # events not handled yet, at the last heartbeat
    seen_at: datetime | None = None
    online: bool = False  # a heartbeat in the last 90 s


declare_reactor = CommandRef[DeclareReactor]("org.Reactor.declare", creates=True)
update_reactor = CommandRef[UpdateReactor]("org.Reactor.update")
remove_reactor = CommandRef[NoPayload]("org.Reactor.remove")
list_reactors = QueryRef[NoParams, list[ReactorRow]]("org.reactors")
