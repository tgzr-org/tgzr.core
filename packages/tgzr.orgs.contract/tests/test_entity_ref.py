"""EntityRef, the one entity reference of clients and DCCs (V3-D51)."""

from __future__ import annotations

import pytest
from tgzr.orgs.contract.builtins.entities import EntityRef, EntityRow


def _row(id: str, code: str, type: str = "shot", name: str = "") -> EntityRow:
    return EntityRow(
        id=id, type=type, code=code, name=name, parent_id=None, path=f"/{id}", depth=0, status="", archived=False
    )


def test_json_round_trip_keeps_the_client_form():
    ref = EntityRef("e3", "shot", "SH010", "PX / EP03 / SH010", "Opening")
    data = ref.to_json()
    assert data == {"id": "e3", "type": "shot", "code": "SH010", "path": "PX / EP03 / SH010", "name": "Opening"}
    assert EntityRef.from_json(data) == ref


def test_missing_fields_are_empty_and_a_missing_id_is_an_error():
    assert EntityRef.from_json({"id": "e3", "code": None}) == EntityRef("e3")
    with pytest.raises(ValueError, match="needs an id"):
        EntityRef.from_json({"code": "SH010"})


def test_label_falls_back_from_path_to_code_to_id():
    assert EntityRef("e3", code="SH010", path="PX / SH010").label == "PX / SH010"
    assert EntityRef("e3", code="SH010").label == "SH010"
    assert EntityRef("e3").label == "e3"


def test_from_row_takes_a_row_or_its_dict():
    row = _row("e3", "SH010", name="Opening")
    assert EntityRef.from_row(row, "PX / SH010") == EntityRef("e3", "shot", "SH010", "PX / SH010", "Opening")
    assert EntityRef.from_row(row.model_dump()) == EntityRef("e3", "shot", "SH010", "", "Opening")


def test_from_path_reads_an_entities_path_result():
    chain = [_row("p", "PX", "project"), _row("ep", "EP03", "episode"), _row("e3", "SH010", name="Opening")]
    assert EntityRef.from_path(chain) == EntityRef("e3", "shot", "SH010", "PX / EP03 / SH010", "Opening")
    with pytest.raises(ValueError, match="names no entity"):
        EntityRef.from_path([])
