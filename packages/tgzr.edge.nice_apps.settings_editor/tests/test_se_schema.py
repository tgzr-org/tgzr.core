"""What the Settings app reads in a key's JSON Schema (V3-D74): kinds, hints, defaults."""

from __future__ import annotations

from tgzr.edge.nice_apps.settings_editor.page import _inherited_map
from tgzr.edge.nice_apps.settings_editor.schema import choices_of, fields_of, format_value, row_schema
from tgzr.orgs.contract.builtins.settings import LevelRow
from tgzr.orgs.modules.naming.contract import NamingSettings, SchemeInfo
from tgzr.orgs.modules.native_apps.contract import NativeAppsSettings
from tgzr.orgs.modules.status.contract import StatusSettings


def test_cascading_types_are_found_by_their_hint():
    fields = {f.name: f for f in fields_of(NativeAppsSettings.model_json_schema())}
    assert {n: f.kind for n, f in fields.items()} == {"apps": "map", "env": "env", "extensions": "map"}
    assert fields["apps"].title == "Apps"  # the field's name, not the type's class name
    assert fields["env"].default == [] and fields["apps"].default == {}
    assert list(fields["apps"].item_schema()["properties"]) == ["version", "requirements", "env"]
    assert list(fields["env"].item_schema()["properties"]) == ["op", "name", "value"]
    assert fields["extensions"].item_schema() == {"type": "string"}


def test_naming_declares_its_choices_and_its_options_schema():
    fields = {f.name: f for f in fields_of(NamingSettings.model_json_schema())}
    assert fields["scheme"].kind == "choices" and fields["scheme"].hint["query"] == "naming.schemes"
    assert fields["options"].kind == "schema_from" and fields["options"].hint["field"] == "scheme"
    rows = [
        SchemeInfo(name="default", title="Codes"),
        SchemeInfo(name="typed", title="Typed", options_schema={"properties": {"sep": {"type": "string"}}}),
    ]
    assert choices_of(rows, fields["scheme"].hint) == {"default": "Codes", "typed": "Typed"}
    assert choices_of(rows, fields["scheme"].hint, "gone")["gone"] == "gone (not installed)"
    assert row_schema(rows, fields["options"].hint, "typed") == {"properties": {"sep": {"type": "string"}}}
    assert row_schema(rows, fields["options"].hint, "default") == {}
    assert row_schema(rows, fields["options"].hint, "gone") is None


def test_values_read_in_one_line():
    assert format_value(None) == "none" and format_value(True) == "true" and format_value("") == '""'
    ops = [{"op": "add", "requirement": "numpy>=2"}, {"op": "set", "name": "A", "value": "1"}]
    assert format_value(ops) == "add numpy>=2, set A=1"
    assert format_value({"a": 1}) == '{"a": 1}'
    assert format_value("x" * 100, 10) == "x" * 9 + "…"


def test_a_map_inherited_from_the_levels_above():
    levels = [
        LevelRow(level="org:self", label="the organization", values={"apps": {"blender": {"version": "5.3"}}}),
        LevelRow(
            level="px",
            label="PX",
            values={"apps": {"blender": {"env": [{"op": "set", "name": "A"}]}, "krita": {"version": "5.2"}}},
        ),
        LevelRow(level="ep", label="EP01", values={"apps": {"blender": {"env": [{"op": "set", "name": "B"}]}}}),
    ]
    entries, origins = _inherited_map(levels, "apps")
    assert entries["blender"] == {"version": "5.3", "env": [{"op": "set", "name": "A"}, {"op": "set", "name": "B"}]}
    assert origins == {"blender": "EP01", "krita": "PX"}


def test_a_map_names_its_entries_and_values_from_queries():
    [by_type] = fields_of(StatusSettings.model_json_schema())
    assert by_type.kind == "map"
    assert by_type.key_hint == {"query": "entities.types", "value": "name", "label": "title"}
    assert by_type.entry_hint["query"] == "status.schemes"
    assert by_type.queries() == ["entities.types", "status.schemes"]
