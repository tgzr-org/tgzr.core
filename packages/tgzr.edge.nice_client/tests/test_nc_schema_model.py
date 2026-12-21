"""Models built from a module's JSON schema (``model_from_schema``)."""

from __future__ import annotations

from tgzr.edge.nice_client.schema_model import model_from_schema
from tgzr.libs.nice.controls.pydantic_ui import ColorField, FieldFactory, StrField


def test_a_field_keeps_its_schema_format_and_a_color_gets_the_color_field():
    model = model_from_schema(
        {"type": "object", "properties": {"color": {"type": "string", "format": "color"}, "name": {"type": "string"}}}
    )
    assert model.model_fields["color"].json_schema_extra == {"format": "color"}
    assert model.model_fields["name"].json_schema_extra is None
    factory = FieldFactory.default()
    assert {s.name: factory.resolve(s) for s in factory.specs(model)} == {"color": ColorField, "name": StrField}
