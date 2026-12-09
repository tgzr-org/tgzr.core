"""Naming on clients (V3-D64): the default scheme, the walk back from a path, refusals."""

from __future__ import annotations

from collections.abc import Sequence

import pytest
from pydantic import BaseModel
from tgzr.libs.naming import (
    Ambiguous,
    DefaultScheme,
    FileSpec,
    NamingScheme,
    NoEntity,
    SceneSpec,
    UnknownScheme,
    Unnameable,
    load_schemes,
)
from tgzr.libs.naming.testing import FakeTree, assert_round_trips
from tgzr.orgs.contract.builtins.entities import EntityRow

FILES = [
    FileSpec(ext="blend"),
    FileSpec(name="comp", ext="exr"),
    FileSpec(name="comp_main", version=12, ext="exr"),
    FileSpec(version=1, ext="blend"),
    FileSpec(name="layout", version=1234, ext="blend"),
]


class Grouped(DefaultScheme):
    """Two nested folders per entity below the top-level entity: <type>s/<code>."""

    name = "grouped"

    def segments(self, entity: EntityRow, parents: Sequence[EntityRow]) -> tuple[str, ...]:
        return (f"{entity.type}s", entity.code)


class Prefixed(DefaultScheme):
    """Options: a prefix before every code."""

    name = "prefixed"

    class Options(BaseModel):
        prefix: str = "x"

    options_model = Options

    def segments(self, entity: EntityRow, parents: Sequence[EntityRow]) -> tuple[str, ...]:
        return (f"{self.options.prefix}{entity.code}",)  # type: ignore[attr-defined]


SCHEMES: dict[str, type[NamingScheme]] = {"default": DefaultScheme, "grouped": Grouped, "prefixed": Prefixed}


@pytest.fixture
def tree():
    t = FakeTree()
    t.px = t.add("project", "PX")
    t.ep01 = t.add("episode", "EP01", t.px)
    t.sh010 = t.add("shot", "SH010", t.ep01)
    t.sh020 = t.add("shot", "SH020", t.ep01, archived=True)
    t.bob = t.add("asset", "bob", t.px)
    return t


def test_default_folders_files_and_round_trips(tree):
    naming = tree.naming(SCHEMES)
    assert naming.folder(tree.px.id) == "PX"
    assert naming.folder(tree.sh010.id) == "PX/EP01/SH010"
    assert naming.file(tree.sh010.id, FileSpec(name="comp_main", version=12, ext="exr")) == (
        "PX/EP01/SH010/SH010-comp_main-v012.exr"
    )
    assert naming.file(tree.sh010.id, FileSpec(version=3, ext="blend")) == "PX/EP01/SH010/SH010-v003.blend"
    assert_round_trips(
        naming, [tree.px, tree.ep01, tree.sh010, tree.sh020, tree.bob], FILES, [SceneSpec(), SceneSpec(instance="2")]
    )


def test_a_path_finds_the_deepest_entity_and_what_is_left(tree):
    naming = tree.naming(SCHEMES)
    path = "px/ep01/sh010/renders/beauty.0001.exr"  # another case: the same entity
    found = naming.entity_of(path, allow_partial_match=True)
    assert (found.entity.id, found.rest, found.spec, found.partial) == (
        tree.sh010.id,
        "renders/beauty.0001.exr",
        None,
        True,
    )
    with pytest.raises(NoEntity, match="no entity is named 'px/ep01/sh010/renders'") as refused:
        naming.entity_of(path)  # a partial match is refused unless allowed
    assert refused.value.located == found
    assert naming.entity_of("PX/EP01/SH010/notes.txt", allow_partial_match=True).spec is None  # not the scheme's
    with pytest.raises(NoEntity):
        naming.entity_of("PX/EP01/SH010/notes.txt")
    found = naming.entity_of("PX/EP01/SH010/SH010-comp.exr")  # a file of the scheme: a full match
    assert (found.spec, found.partial) == (FileSpec(name="comp", ext="exr"), False)
    assert naming.entity_of("PX/EP01/SH099", allow_partial_match=True).entity.id == tree.ep01.id
    assert naming.entity_of("PX/EP01/").rest == ""  # the folder itself
    with pytest.raises(NoEntity, match="no top-level entity"):
        naming.entity_of("PY/EP01")
    for bad in ("/PX/EP01", "PX/../PY", "PX\\EP01"):
        with pytest.raises(NoEntity):
            naming.entity_of(bad)


def test_unnameable_codes_and_file_names_are_refused_never_rewritten(tree):
    naming = tree.naming(SCHEMES)
    for code in ("A:B", "CON", "nul.txt", "end.", "end ", "a/b", "x" * 101, ".tgzr"):
        row = tree.add("shot", code, tree.ep01)
        with pytest.raises(Unnameable):
            naming.folder(row.id)
        tree.rows.pop(row.id)
    for spec in (FileSpec(name="comp-main", ext="exr"), FileSpec(name="v2", ext="exr"), FileSpec(ext="tar.gz")):
        with pytest.raises(Unnameable):
            naming.file(tree.sh010.id, spec)
    with pytest.raises(Unnameable, match="instance"):
        naming.scene_path(tree.sh010.id, SceneSpec(instance="a-b"))


def test_siblings_must_differ_without_case(tree):
    naming = tree.naming(SCHEMES)
    twin = tree.add("shot", "sh010", tree.ep01)
    with pytest.raises(Ambiguous, match="without case"):
        naming.folder(tree.sh010.id)
    with pytest.raises(Ambiguous):
        naming.entity_of("PX/EP01/SH010")
    problems = naming.check(tree.px.id)
    assert {p.entity.id for p in problems} == {tree.sh010.id, twin.id}
    tree.rows.pop(twin.id)
    assert naming.check(tree.px.id) == []


def test_another_scheme_tells_types_apart_with_nested_folders(tree):
    tree.add("asset", "SH010", tree.ep01)  # an asset with a shot's code: same folder under default
    assert tree.naming(SCHEMES).check(tree.px.id)
    tree.set_scheme(tree.px.id, "grouped")
    naming = tree.naming(SCHEMES)
    assert naming.folder(tree.sh010.id) == "PX/episodes/EP01/shots/SH010"
    assert naming.check(tree.px.id) == []
    assert_round_trips(naming, [tree.sh010, tree.bob], FILES, scenes=())
    with pytest.raises(Ambiguous):  # its scenes are named as by default: the codes alone
        naming.entity_of_scene(tree.px.id, naming.scene_path(tree.sh010.id))
    found = naming.entity_of("PX/episodes/EP01/shots", allow_partial_match=True)  # the shots' shared folder
    assert (found.entity.id, found.rest) == (tree.ep01.id, "shots")


def test_a_sibling_whose_folders_start_with_another_s_is_ambiguous(tree):
    class Odd(DefaultScheme):
        name = "odd"

        def segments(self, entity: EntityRow, parents: Sequence[EntityRow]) -> tuple[str, ...]:
            return ("shots", entity.code) if entity.type == "shot" else (entity.code,)

    shots = tree.add("episode", "SHOTS", tree.px)  # its folder "SHOTS" starts the shots' "shots/..."
    tree.add("shot", "SH900", tree.px)
    naming = tree.naming({"default": Odd})
    with pytest.raises(Ambiguous):
        naming.folder(shots.id)
    assert naming.folder(tree.ep01.id) == "PX/EP01"
    assert {p.entity.code for p in naming.check(tree.px.id)} == {"SHOTS", "SH900"}


def test_the_scheme_and_its_options_come_from_the_top_level_entity(tree):
    tree.set_scheme(None, "prefixed", {"prefix": "org_"})
    assert tree.naming(SCHEMES).folder(tree.ep01.id) == "PX/org_EP01"
    py = tree.add("project", "PY")
    tree.set_scheme(py.id, "prefixed")  # chosen without options: its defaults, not the org root's
    assert tree.naming(SCHEMES).folder(tree.add("episode", "EP01", py).id) == "PY/xEP01"
    tree.set_scheme(py.id, "nope")
    with pytest.raises(UnknownScheme, match="no client package"):
        tree.naming(SCHEMES).folder(py.id)


def test_hidden_ancestors_give_no_path(tree):
    tree.hidden.add(tree.px.id)
    with pytest.raises(NoEntity, match="ancestors"):
        tree.naming(SCHEMES).folder(tree.sh010.id)


def test_scenes_in_the_default_scheme(tree):
    naming = tree.naming(SCHEMES)
    assert naming.scene_path(tree.sh010.id) == ("EP01", "SH010")
    assert naming.scene_path(tree.bob.id, SceneSpec(instance="2")) == ("bob-2",)
    found, spec = naming.entity_of_scene(tree.px.id, ("bob-2",))
    assert (found.id, spec) == (tree.bob.id, SceneSpec(instance="2"))
    with pytest.raises(Unnameable, match="top-level entity"):
        naming.scene_path(tree.px.id)
    with pytest.raises(NoEntity):
        naming.entity_of_scene(tree.px.id, ("EP01", "SH999"))


def test_installed_schemes():
    assert load_schemes()["default"] is DefaultScheme
