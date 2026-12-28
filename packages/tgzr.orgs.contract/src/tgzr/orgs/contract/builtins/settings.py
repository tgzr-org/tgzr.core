"""The ``settings`` builtin's contract (V3-D49, settings.md): settings inherited down the entity tree.

A module declares keys with a model from its own contract::

    class ProjectSettings(BaseModel):
        fps: float = 24.0
        color_space: Literal["ACEScg", "sRGB"] = "ACEScg"

    project = SettingsKeyRef[ProjectSettings]("symphony.project")

and reads the effective values for an entity (``None``: the org root)::

    values: ProjectSettings = session.settings(project, entity_id)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field
from tgzr.orgs.contract.builtins.entities import EntityRef
from tgzr.orgs.contract.refs import CommandRef, NoParams, QueryRef

__all__ = [
    "EffectiveManyParams",
    "EffectiveParams",
    "EffectiveSettings",
    "FieldSource",
    "IgnoredField",
    "KeyRow",
    "LevelRow",
    "LevelsParams",
    "OverrideRow",
    "OverridesParams",
    "SetSettings",
    "SettingsKeyAt",
    "UnsetSettings",
    "effective_many",
    "effective_settings",
    "settings_overrides",
    "set_settings",
    "settings_keys",
    "settings_levels",
    "unset_settings",
]


class SetSettings(BaseModel):
    entity_id: str | None = Field(default=None, description="None: the org root")
    key: str = Field(description="<module namespace>.<name>")
    values: dict[str, Any] = Field(description="Only the fields to set at this level")
    message: str = Field(default="", max_length=500, description="Kept forever: no personal data")


class UnsetSettings(BaseModel):
    entity_id: str | None = None
    key: str
    fields: list[str] = Field(min_length=1, description="Fields given back to the level above")
    message: str = Field(default="", max_length=500)


class EffectiveParams(BaseModel):
    entity_id: str | None = None
    key: str


class EffectiveManyParams(BaseModel):
    """One key for many entities at once (a table of entities): one answer per entity."""

    entity_ids: list[str] = Field(min_length=1, max_length=10_000)
    key: str


class LevelsParams(BaseModel):
    entity_id: str | None = None
    key: str


class KeyRow(BaseModel):
    name: str
    title: str
    description: str
    module: str
    schema_: dict[str, Any] = Field(alias="schema")
    read: str
    write: str
    levels: str = "all"  # or "top_level": the org root and its direct children (any type) only; "org": the root

    model_config = {"populate_by_name": True}


class FieldSource(BaseModel):
    """Where a field's effective value comes from: ``level`` is an entity id or
    ``org:self``, None for a level the caller may not read (``label`` "inherited")."""

    level: str | None
    label: str


class IgnoredField(BaseModel):
    level: str | None
    label: str
    field: str
    reason: str


class EffectiveSettings(BaseModel):
    key: str
    entity_id: str | None
    values: dict[str, Any]  # the effective model, in its JSON form
    sources: dict[str, FieldSource]  # only the fields set somewhere (the others are defaults)
    ignored: list[IgnoredField] = Field(default_factory=list[IgnoredField])
    # Per CascadingMap field, per entry: the last level that set it (V3-D74)
    entry_sources: dict[str, dict[str, FieldSource]] = Field(default_factory=dict[str, dict[str, FieldSource]])


class LevelRow(BaseModel):
    level: str | None  # None: a level the caller may not read
    label: str
    values: dict[str, Any]
    changed_by: str | None = None
    changed_at: datetime | None = None
    changed_by_name: str | None = Field(default=None, description="The member's display name (None: not a member)")


class OverridesParams(BaseModel):
    key: str


class OverrideRow(BaseModel):
    """A level that sets fields of a key (``settings.overrides``, V3-D74)."""

    level: str  # an entity id, or "org:self"
    label: str
    fields: list[str]
    ancestors: list[str] = Field(default_factory=list[str])  # entity ids, from the top level down


@dataclass(frozen=True)
class SettingsKeyAt:
    """A settings key seen from a level: the item of the Settings app's action contexts
    (``settings_editor.key_toolbar``, ``settings_editor.compare_toolbar``; V3-D74).

    ``key`` is the key's name (``"native_apps.settings"``), ``at`` the level (None: the org
    root). ``has_changes``: the editor holds staged edits; actions see the saved values only."""

    key: str
    at: EntityRef | None = None
    has_changes: bool = False


set_settings = CommandRef[SetSettings]("settings.Value.set", creates=True)
unset_settings = CommandRef[UnsetSettings]("settings.Value.unset", creates=True)
settings_keys = QueryRef[NoParams, list[KeyRow]]("settings.keys")
effective_settings = QueryRef[EffectiveParams, EffectiveSettings]("settings.effective")
effective_many = QueryRef[EffectiveManyParams, list[EffectiveSettings]]("settings.effective_many")
settings_levels = QueryRef[LevelsParams, list[LevelRow]]("settings.levels")
settings_overrides = QueryRef[OverridesParams, list[OverrideRow]]("settings.overrides")
