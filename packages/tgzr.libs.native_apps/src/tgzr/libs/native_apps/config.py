"""This computer's native apps (V3-D61): Native Apps' own data in the home,
``orgs/<org>/apps/native_apps/config.json``. Never a user document nor org data: an
executable path, or a developer's checkout installed editable, belongs to the computer."""

from __future__ import annotations

import json
import os
from pathlib import Path

from pydantic import BaseModel, Field

__all__ = ["AppConfig", "ConfigFile", "NativeAppsConfig"]


class AppConfig(BaseModel):
    """One app on this computer: its executables (``executables`` per version for a plugin
    with versions, ``executable`` for one without) and its **editable packages**: project
    folders installed editable in every environment of the app built here."""

    executable: str | None = None
    executables: dict[str, str] = Field(default_factory=dict)
    editable: list[str] = Field(default_factory=list)


class NativeAppsConfig(BaseModel):
    apps: dict[str, AppConfig] = Field(default_factory=dict)

    def app(self, name: str) -> AppConfig:
        return self.apps.get(name) or AppConfig()


class ConfigFile:
    """The configuration file, read at each use (another process may have changed it)."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> NativeAppsConfig:
        try:
            return NativeAppsConfig.model_validate_json(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return NativeAppsConfig()
        except ValueError as e:
            raise ValueError(f"{self.path} is not a valid Native Apps configuration: {e}") from e

    def save(self, config: NativeAppsConfig) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(config.model_dump(mode="json"), indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def set_executable(self, app: str, version: str | None, path: str | None) -> NativeAppsConfig:
        """Set (or, with ``path`` None, remove) an app's executable, for ``version`` or for
        an app without versions."""
        config = self.load()
        entry = config.app(app).model_copy(deep=True)
        if version is None:
            entry.executable = path or None
        elif path:
            entry.executables[version] = path
        else:
            entry.executables.pop(version, None)
        config.apps[app] = entry
        self.save(config)
        return config

    def add_editable(self, app: str, folder: str) -> NativeAppsConfig:
        """Install ``folder`` (a project) editable in ``app``'s environments on this computer."""
        config = self.load()
        entry = config.app(app).model_copy(deep=True)
        if folder not in entry.editable:
            entry.editable.append(folder)
        config.apps[app] = entry
        self.save(config)
        return config

    def remove_editable(self, app: str, folder: str) -> NativeAppsConfig:
        config = self.load()
        entry = config.app(app).model_copy(deep=True)
        entry.editable = [f for f in entry.editable if f != folder]
        config.apps[app] = entry
        self.save(config)
        return config
