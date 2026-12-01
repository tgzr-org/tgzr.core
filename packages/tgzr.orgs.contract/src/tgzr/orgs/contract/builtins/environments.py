"""The ``environments`` builtin's contract (V3-D18, V3-D19; requirements-and-environments.md).

Every entity may carry one environment spec per **profile** (``python``,
``launchers``, ``dcc:<name>``, ``farm:<name>``); ``entity_id=None`` is the org root
(``org:self``), whose spec every entity inherits. The effective spec of an
``(entity, profile)`` folds module contributions, the org root spec, each
ancestor's spec and the entity's own. The org resolves an effective spec for a
target into a content-addressed lock (``environments.context``).
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from tgzr.orgs.contract.events import DomainEvent
from tgzr.orgs.contract.refs import CommandRef, QueryRef

__all__ = [
    "PROFILE_PATTERN",
    "ClearSpec",
    "ContextParams",
    "EnvContextResult",
    "EnvSpec",
    "ExplainEntry",
    "ExplainStep",
    "LockFailed",
    "LockRefreshed",
    "LockResolved",
    "RecordLockFailed",
    "RecordLockResolved",
    "RefreshLocks",
    "ReqOp",
    "SetSpec",
    "SpecChanged",
    "SpecCleared",
    "SpecRow",
    "SpecsParams",
    "TargetModel",
    "clear_spec",
    "context",
    "record_failed",
    "record_resolved",
    "refresh",
    "set_spec",
    "specs",
]

# python | dcc:<name> | farm:<name>
# launchers (V3-D60): the packages whose launchers find, probe and start DCCs and tools
PROFILE_PATTERN = r"^(python|launchers|dcc:[a-z0-9][a-z0-9_.-]{0,39}|farm:[a-z0-9][a-z0-9_.-]{0,39})$"
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class ReqOp(BaseModel):
    """One operation on the inherited requirements (applied in order)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["add", "override", "constrain", "remove"]
    requirement: str = Field(min_length=1, max_length=500, description="PEP 508; for 'remove', a bare name")

    @field_validator("requirement")
    @classmethod
    def _requirement(cls, v: str, info: Any) -> str:
        from packaging.requirements import InvalidRequirement, Requirement

        v = v.strip()
        if info.data.get("op") == "remove":
            if not _NAME.match(v):
                raise ValueError(f"'remove' takes a bare package name, got {v!r}")
            return v
        try:
            req = Requirement(v)
        except InvalidRequirement as e:
            raise ValueError(f"invalid requirement {v!r}: {e}") from None
        if req.url:
            raise ValueError(f"{v!r} is a URL requirement; packages come from the org's trusted indexes")
        return v


class EnvSpec(BaseModel):
    """One per (entity, profile); every field optional."""

    model_config = ConfigDict(extra="forbid")

    interpreter: str | None = Field(
        default=None, max_length=50, description="'3.12' for python/farm; a DCC version range for dcc ('~=5.3.0')"
    )
    ops: list[ReqOp] = Field(default_factory=list[ReqOp], max_length=500)
    env: dict[str, str | None] = Field(
        default_factory=dict[str, str | None], description="Environment variables; None unsets an inherited one"
    )
    indexes: list[str] | None = Field(
        default=None, description="A subset of the org's trusted indexes, in priority order; None = inherit"
    )


# -- events ------------------------------------------------------------------------------


class SpecChanged(DomainEvent):
    TOPIC = "environments.Spec.Changed"
    entity_id: str | None  # None: the org root (org:self)
    profile: str
    spec: dict[str, Any]  # an EnvSpec


class SpecCleared(DomainEvent):
    TOPIC = "environments.Spec.Cleared"
    entity_id: str | None
    profile: str


class LockResolved(DomainEvent):
    """Which lock serves a spec hash on a target. ``text`` is the lock itself
    (locks are content-addressed by ``lock_hash``; the store keeps one copy)."""

    TOPIC = "environments.Lock.Resolved"
    spec_hash: str
    target: str  # "<python_version> <python_platform>"
    lock_hash: str
    text: str
    # Who asked, when an agent's request caused the resolution (known targets, V3-D19).
    profile: str | None = None
    dcc_version: str | None = None
    provided: dict[str, str] = Field(default_factory=dict[str, str])


class LockFailed(DomainEvent):
    TOPIC = "environments.Lock.Failed"
    spec_hash: str
    target: str
    error: str  # uv's message
    # Who asked, when an agent's request caused the resolution (known targets, V3-D19).
    profile: str | None = None
    dcc_version: str | None = None
    provided: dict[str, str] = Field(default_factory=dict[str, str])


class LockRefreshed(DomainEvent):
    """Someone asked to resolve a subtree's locks again (new versions only on request)."""

    TOPIC = "environments.Lock.Refreshed"
    scope: dict[str, Any]  # {"entity_id": str | None, "profile": str}
    by: str


# -- commands ----------------------------------------------------------------------------


class SetSpec(BaseModel):
    entity_id: str | None = Field(default=None, description="None: the org root spec (org:self)")
    profile: str = Field(pattern=PROFILE_PATTERN)
    spec: EnvSpec


class ClearSpec(BaseModel):
    entity_id: str | None = None
    profile: str = Field(pattern=PROFILE_PATTERN)


class RefreshLocks(BaseModel):
    entity_id: str | None = Field(default=None, description="The subtree's root; None: the whole org")
    profile: str = Field(pattern=PROFILE_PATTERN)


class RecordLockResolved(BaseModel):
    spec_hash: str
    target: str
    lock_hash: str
    text: str
    # Who asked, when an agent's request caused the resolution (known targets, V3-D19).
    profile: str | None = None
    dcc_version: str | None = None
    provided: dict[str, str] = Field(default_factory=dict[str, str])


class RecordLockFailed(BaseModel):
    spec_hash: str
    target: str
    error: str
    # Who asked, when an agent's request caused the resolution (known targets, V3-D19).
    profile: str | None = None
    dcc_version: str | None = None
    provided: dict[str, str] = Field(default_factory=dict[str, str])


# Spec streams are keyed by (entity, profile): set/clear name them in the payload.
set_spec = CommandRef[SetSpec]("environments.Spec.set", creates=True)
clear_spec = CommandRef[ClearSpec]("environments.Spec.clear", creates=True)
refresh = CommandRef[RefreshLocks]("environments.Lock.refresh", creates=True)
# Used by the org itself (system principal) when it resolves.
record_resolved = CommandRef[RecordLockResolved]("environments.Lock.record_resolved", creates=True)
record_failed = CommandRef[RecordLockFailed]("environments.Lock.record_failed", creates=True)

# -- queries -----------------------------------------------------------------------------


class TargetModel(BaseModel):
    python_version: str = Field(description="e.g. '3.12'; for python/farm profiles the spec's interpreter wins")
    python_platform: str = Field(description="A uv target, e.g. 'x86_64-pc-windows-msvc'")


class ContextParams(BaseModel):
    entity_id: str | None = Field(default=None, description="None: the org root")
    profile: str = Field(default="python", pattern=PROFILE_PATTERN)
    dcc_version: str | None = None
    target: TargetModel | None = Field(
        default=None, description="Required, except with farm (its platform then chooses)"
    )
    provided: dict[str, str] = Field(
        default_factory=dict[str, str], description="The DCC's bundled distributions (name -> version)"
    )
    resolve: bool = Field(default=True, description="False: answer without resolving a missing lock")
    farm: bool = Field(
        default=False,
        description="A dcc: profile for the farm (V3-D57): the target and bundled packages come from the DCC "
        "installs the enrolled hosts reported (dcc_version required); no DCC on the asking side",
    )

    @model_validator(mode="after")
    def _target_or_farm(self) -> ContextParams:
        if self.farm:
            if not self.profile.startswith("dcc:") or not self.dcc_version:
                raise ValueError("farm: a dcc: profile and its dcc_version")
        elif self.target is None:
            raise ValueError("target: required (or farm with a dcc: profile)")
        return self

    @model_validator(mode="before")
    @classmethod
    def _flat_target(cls, data: Any) -> Any:
        # GET /queries/environments/context takes flat params: python_version, python_platform.
        if isinstance(data, dict) and "target" not in data and "python_platform" in data:
            flat: dict[str, Any] = {str(k): v for k, v in data.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
            flat["target"] = {
                "python_version": flat.pop("python_version", ""),
                "python_platform": flat.pop("python_platform"),
            }
            return flat
        return data  # pyright: ignore[reportUnknownVariableType]


class ExplainStep(BaseModel):
    level: str  # "module:<ns>", "org", or "entity:<id>"
    label: str  # a readable name of the level (module namespace, "org", entity type and code)
    op: str  # add | override | constrain | remove
    requirement: str
    effect: str  # added | intersected | replaced | constrained | constraint | removed | ignored


class ExplainEntry(BaseModel):
    package: str  # canonical name
    requirement: str | None  # in the effective spec; None: removed or only a constraint
    constraint: str | None = None  # passed to uv as a constraint
    steps: list[ExplainStep]


class EnvContextResult(BaseModel):
    entity_id: str | None
    profile: str
    target: TargetModel
    spec_hash: str
    lock_hash: str | None
    lock_url: str | None
    error: str | None = Field(default=None, description="uv's message when the spec does not resolve")
    resolved_at: float | None = None
    interpreter: str | None
    env: dict[str, str]
    unset: list[str] = Field(default_factory=list[str], description="Variables the context unsets")
    indexes: list[str]
    requirements: list[str]
    constraints: list[str]
    explain: list[ExplainEntry]
    module_errors: dict[str, str] = Field(default_factory=dict[str, str])


class SpecsParams(BaseModel):
    entity_id: str | None = Field(default=None, description="None: the org root's specs")
    profile: str | None = None


class SpecRow(BaseModel):
    entity_id: str | None
    profile: str
    spec: EnvSpec


context = QueryRef[ContextParams, EnvContextResult]("environments.context")
specs = QueryRef[SpecsParams, list[SpecRow]]("environments.specs")
