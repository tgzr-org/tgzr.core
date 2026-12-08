"""The native_apps module's contract: its settings key, importable without the org (V3-D10).

Clients read it typed::

    from tgzr.orgs.modules.native_apps import contract

    settings = session.settings(contract.settings, entity_id)  # a NativeAppsSettings
    blender = settings.app("blender")  # an AppSettings (empty when nothing is set)
    requirements = blender.requirements.apply()

The operations cascade down the entity tree (V3-D61): a shot adds to its project's
requirements; ``version`` is a plain field (a shot's replaces its project's).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field
from tgzr.orgs.contract import SettingsKeyRef
from tgzr.orgs.contract.cascading import CascadingMap, EnvVarOps, RequirementOps

__all__ = ["NAMESPACE", "AppSettings", "NativeAppsSettings", "settings"]

NAMESPACE = "native_apps"


class AppSettings(BaseModel):
    """One native app's settings for an entity."""

    model_config = ConfigDict(extra="forbid")

    version: str | None = Field(
        default=None, max_length=50, description="The version to run (one the app's plugin supports); none: its default"
    )
    requirements: RequirementOps = Field(
        default_factory=RequirementOps, description="Python packages installed for the app (apps with Python)"
    )
    env: EnvVarOps = Field(default_factory=EnvVarOps, description="Environment variables of the app")


class NativeAppsSettings(BaseModel):
    """The native apps of an entity's context."""

    model_config = ConfigDict(extra="forbid")

    apps: CascadingMap[AppSettings] = Field(
        default_factory=CascadingMap[AppSettings], description="Per app name (its plugin's name): its settings"
    )
    env: EnvVarOps = Field(default_factory=EnvVarOps, description="Environment variables of every app")
    extensions: CascadingMap[str] = Field(
        default_factory=CascadingMap[str],
        description="Per file extension ('.exr'): the app opening it, when several installed apps can",
    )

    def app(self, name: str) -> AppSettings:
        return self.apps.root.get(name) or AppSettings()


settings = SettingsKeyRef[NativeAppsSettings](f"{NAMESPACE}.settings")
