"""Cascading settings types (V3-D61)."""

from __future__ import annotations

import pytest
from pydantic import BaseModel, Field, ValidationError
from tgzr.orgs.contract.cascading import (
    CascadingMap,
    EnvVarOp,
    EnvVarOps,
    RequirementOp,
    RequirementOps,
    cascade_values,
    is_cascading,
)


def test_requirement_ops_add_remove_and_change_versions():
    ops = RequirementOps.cascade(
        RequirementOps.of(("add", "numpy>=1.26"), ("add", "Studio_Tools[blender]>=1; python_version>='3.11'")),
        RequirementOps.of(("version", "studio-tools>=2"), ("remove", "numpy"), ("add", "pillow")),
    )
    assert ops.apply() == ["pillow", 'Studio_Tools[blender]>=2; python_version >= "3.11"']
    assert RequirementOps.of(("add", "a>=1"), ("add", "A==2")).apply() == ["A==2"]  # same package: replaced


def test_requirement_ops_that_change_nothing_are_explained():
    ops = RequirementOps.of(("remove", "numpy"), ("version", "pillow>=10"))
    assert ops.apply() == []
    assert ops.explain() == ["remove numpy: not required", "version pillow>=10: pillow is not required"]


def test_requirement_ops_are_checked():
    with pytest.raises(ValidationError, match="bare package name"):
        RequirementOp(op="remove", requirement="numpy>=1")
    with pytest.raises(ValidationError, match="invalid requirement"):
        RequirementOp(op="add", requirement="numpy >>> 1")
    with pytest.raises(ValidationError, match="URL requirement"):
        RequirementOp(op="add", requirement="tools @ https://example.com/tools.whl")


def test_env_var_ops():
    ops = EnvVarOps.of(
        ("set", "STUDIO", "acme"),
        ("delete", "DEBUG"),
        ("prepend_path", "PATH", "/opt/a"),
        ("append_path", "PATH", "/opt/z"),
        ("ensure_in_path", "PATH", "/usr/bin"),
        ("ensure_in_path", "PATH", "/opt/new"),
    )
    env = ops.apply({"PATH": "/usr/bin", "DEBUG": "1"}, pathsep=":")
    assert env == {"PATH": "/opt/a:/usr/bin:/opt/z:/opt/new", "STUDIO": "acme"}
    assert EnvVarOps.of(("append_path", "PYTHONPATH", "C:\\x")).apply(pathsep=";") == {"PYTHONPATH": "C:\\x"}
    with pytest.raises(ValidationError, match="needs a value"):
        EnvVarOp(op="prepend_path", name="PATH")
    with pytest.raises(ValidationError, match="invalid environment variable name"):
        EnvVarOp(op="set", name="A-B", value="1")


class App(BaseModel):
    version: str | None = None
    requirements: RequirementOps = Field(default_factory=RequirementOps)


class Settings(BaseModel):
    env: EnvVarOps = Field(default_factory=EnvVarOps)
    apps: CascadingMap[App] = Field(default_factory=CascadingMap[App])
    extensions: CascadingMap[str] = Field(default_factory=CascadingMap[str])
    label: str = ""


def test_maps_cascade_entry_by_entry_and_field_by_field():
    org = {"apps": {"blender": {"version": "5.3", "requirements": [{"op": "add", "requirement": "a"}]}}}
    shot = {
        "apps": {"blender": {"requirements": [{"op": "add", "requirement": "b"}]}, "krita": {"version": "5"}},
        "extensions": {".exr": "nuke"},
        "label": "shot",
    }
    s = Settings.model_validate(cascade_values(Settings, cascade_values(Settings, {}, org), shot))
    assert s.apps.root["blender"].version == "5.3"
    assert s.apps.root["blender"].requirements.apply() == ["a", "b"]
    assert s.apps.root["krita"].version == "5" and s.extensions.root == {".exr": "nuke"} and s.label == "shot"
    again = cascade_values(Settings, {"extensions": {".exr": "nuke", ".png": "krita"}}, {"extensions": {".exr": "rv"}})
    assert again["extensions"] == {".exr": "rv", ".png": "krita"}  # scalar entries replace


def test_only_cascading_types_are_cascading():
    assert is_cascading(RequirementOps) and is_cascading(EnvVarOps) and is_cascading(CascadingMap[App])
    assert not is_cascading(dict) and not is_cascading(str) and not is_cascading(None)
