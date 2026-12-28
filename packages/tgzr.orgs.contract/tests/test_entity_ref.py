"""EntityRef, the one entity reference of clients and native apps (V3-D51)."""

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


def test_a_path_text_matches_the_entity_and_its_ancestors():
    from tgzr.orgs.contract.builtins.entities import EntityFilter, EntityRow

    def row(i: str, code: str, name: str = "") -> EntityRow:
        return EntityRow(
            id=i,
            type="t",
            code=code,
            name=name or code,
            parent_id=None,
            path=f"/{i}",
            depth=0,
            status="",
            archived=False,
        )

    px, assets, bob = row("1", "PX"), row("2", "assets"), row("3", "bob", "Bob")
    assert EntityFilter(text="px / BOB").path_pieces() == ["px", "bob"]
    assert EntityFilter(text="bob").matches(bob)
    assert EntityFilter(text="px/bob").matches(bob, [px, assets])
    assert EntityFilter(text="assets/px/bob").matches(bob, [px, assets])
    assert not EntityFilter(text="py/bob").matches(bob, [px, assets])
    assert not EntityFilter(text="//").matches(bob, [])
    with pytest.raises(ValueError, match="needs the entity's ancestors"):
        EntityFilter(text="px/bob").matches(bob)


def test_codes_and_names_refuse_a_slash():
    from pydantic import ValidationError
    from tgzr.orgs.contract.builtins.entities import CreateEntity, RenameEntity

    with pytest.raises(ValidationError, match="cannot contain '/'"):
        CreateEntity(type="shot", code="SH/1")
    with pytest.raises(ValidationError, match="cannot contain '/'"):
        RenameEntity(code="SH1", name="a/b")
    assert CreateEntity(type="shot", code="SH1", name="Bob the builder").name == "Bob the builder"


def test_attributes_come_with_the_orgs_rows_and_are_none_when_unknown():
    row = _row("e3", "SH010").model_copy(update={"attributes": {"fps": 24}})
    assert EntityRef.from_row(row).attributes == {"fps": 24}
    assert EntityRef.from_path([_row("p", "PX", "project"), row.model_dump()]).attributes == {"fps": 24}
    assert EntityRef.from_row(_row("e3", "SH010")).attributes == {}  # known: none
    assert EntityRef("e3").attributes is None
    assert EntityRef.from_row({"id": "e3", "code": "SH010"}).attributes is None


def test_attributes_do_not_say_which_entity_it_is():
    plain, full = EntityRef("e3", "shot"), EntityRef("e3", "shot", attributes={"fps": 24})
    assert plain == full and len({plain, full}) == 1
    assert "attributes" not in full.to_json()
    assert EntityRef.from_json(full.to_json()).attributes is None
