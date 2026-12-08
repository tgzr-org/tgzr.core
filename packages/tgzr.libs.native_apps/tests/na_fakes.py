"""Fakes for Native Apps' tests: settings levels like the org's settings builtin, and a runner."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from typing import Any

from tgzr.libs.native_apps import NativeApp
from tgzr.orgs.contract.builtins.settings import LevelRow
from tgzr.orgs.contract.cascading import cascade_values
from tgzr.orgs.modules.native_apps import contract


class FakeSession:
    """``levels``: entity id -> [(level, label, raw values)] from the org root; ``paths``:
    entity id -> its ``entities.path`` rows (root first)."""

    def __init__(
        self,
        levels: Mapping[str, list[tuple[str, str, dict[str, Any]]]] | None = None,
        indexes=(),
        paths: Mapping[str, list[dict[str, Any]]] | None = None,
        type_icons: Mapping[str, str] | None = None,
    ) -> None:
        self.levels = dict(levels or {})
        self.indexes = list(indexes)
        self.paths = dict(paths or {})
        self.type_icons = dict(type_icons or {})  # entity type -> icon (entities.types)
        self.queries: list[str] = []

    def settings(self, ref: Any, entity_id: str | None = None) -> Any:
        raw: dict[str, Any] = {}
        for _level, _label, values in self.levels.get(entity_id or "", []):
            raw = cascade_values(contract.NativeAppsSettings, raw, values)
        return ref.validate(raw)

    def query(self, ref: Any, params: Any = None) -> Any:
        self.queries.append(ref.name)
        if ref.name == "settings.levels":
            rows = self.levels.get(params["entity_id"], [])
            return [LevelRow(level=lvl, label=label, values=values) for lvl, label, values in rows]
        if ref.name == "org.publisher_policy":
            from tgzr.orgs.contract.builtins.org import PublisherPolicyRow

            return PublisherPolicyRow(
                org="test", accepted={f"p{i}": u for i, u in enumerate(self.indexes)}, default=False
            )
        if ref.name == "entities.types":
            from tgzr.orgs.contract.builtins.entities import EntityTypeRow

            return [
                EntityTypeRow(
                    id=name,
                    name=name,
                    title=name,
                    icon=icon,
                    allowed_parents=[],
                    attributes_schema={},
                    code_pattern=None,
                )
                for name, icon in self.type_icons.items()
            ]
        if ref.name == "entities.path":
            if params["id"] not in self.paths:
                raise LookupError(f"not_found: {params['id']}")  # as the org: gone or not readable
            return self.paths[params["id"]]
        raise AssertionError(ref.name)


class FakeRunner:
    def __init__(self) -> None:
        self.bodies: list[dict[str, Any]] = []

    def spawn(self, body: Mapping[str, Any]) -> dict[str, Any]:
        self.bodies.append(dict(body))
        return {"id": f"run{len(self.bodies)}", **body}


class Pyapp(NativeApp):
    """An "app" that is this Python, with versions."""

    name = "pyapp"
    title = "PyApp"
    extensions = (".py", ".pyw")
    versions = {
        "1.0": f"{sys.version_info.major}.{sys.version_info.minor}",
        "2.0": f"{sys.version_info.major}.{sys.version_info.minor}",
    }
    finds_installs = True

    def find_installs(self):
        from pathlib import Path

        from tgzr.libs.native_apps import Install

        return [Install("2.0", Path(sys.executable))]

    def runtime_requirements(self, version):
        return ["pyapp-runtime"]


class Viewer(NativeApp):
    """A basic plugin: no versions, no Python."""

    name = "viewer"
    title = "Viewer"
    extensions = (".png", ".py")
