"""Test a naming scheme without an org (V3-D64)::

    from tgzr.libs.naming.testing import FakeTree, assert_round_trips

    tree = FakeTree()
    px = tree.add("project", "PX")
    sh010 = tree.add("shot", "SH010", tree.add("episode", "EP01", px))
    tree.set_scheme(px.id, "typed")
    naming = tree.naming({"typed": TypedScheme})
    assert naming.folder(sh010.id) == "PX/episode_EP01/shot_SH010"
    assert_round_trips(naming, [sh010], [FileSpec(name="comp", version=3, ext="exr")])

``FakeTree`` answers what :class:`~tgzr.libs.naming.Naming` asks an org: ``entities.path``,
``entities.children`` and ``settings.effective`` for ``naming.scheme`` (folded down the tree
like the org does).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from types import SimpleNamespace
from typing import Any

from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.contract.builtins.entities import EntityRow
from tgzr.orgs.modules.naming.contract import scheme_key

from .naming import Naming
from .scheme import FileSpec, NamingScheme, SceneSpec

__all__ = ["FakeTree", "assert_round_trips"]

ORG_ROOT = "org:self"


class FakeTree:
    """An org's entity tree and its ``naming.scheme`` values, in memory. ``hidden``: ids the
    caller may not read (left out of every answer, like the org does)."""

    def __init__(self) -> None:
        self.rows: dict[str, EntityRow] = {}
        self.values: dict[str, dict[str, Any]] = {}  # level -> raw values
        self.hidden: set[str] = set()
        self.queries: list[str] = []

    def add(self, type_name: str, code: str, parent: EntityRow | None = None, *, archived: bool = False) -> EntityRow:
        entity_id = f"{type_name}-{len(self.rows)}"
        path = f"{parent.path if parent else ''}/{entity_id}"
        row = EntityRow(
            id=entity_id,
            type=type_name,
            code=code,
            name=code,
            parent_id=parent.id if parent else None,
            path=path,
            depth=path.count("/") - 1,
            status="",
            archived=archived,
        )
        self.rows[entity_id] = row
        return row

    def set_scheme(self, level: str | None, scheme: str, options: Mapping[str, Any] | None = None) -> None:
        """Set ``naming.scheme`` on the org root (``None``) or a top-level entity, with its options."""
        self.values[level or ORG_ROOT] = {"scheme": scheme, "options": dict(options or {})}

    def naming(self, schemes: Mapping[str, type[NamingScheme]]) -> Naming:
        return Naming(self, schemes)

    def _visible(self, rows: Iterable[EntityRow]) -> list[EntityRow]:
        return [r for r in rows if r.id not in self.hidden]

    # -- what Naming asks --------------------------------------------------------------

    def query(self, ref: Any, params: Any = None) -> Any:
        self.queries.append(ref.name)
        if ref.name == entities.path.name:
            ids = [i for i in self.rows[params["id"]].path.split("/") if i] if params["id"] in self.rows else []
            return self._visible(self.rows[i] for i in ids)
        if ref.name == entities.children.name:
            parent = params.get("parent_id")
            archived = params.get("include_archived", False)
            rows = [r for r in self.rows.values() if r.parent_id == parent and (archived or not r.archived)]
            return self._visible(sorted(rows, key=lambda r: r.code))
        raise LookupError(f"FakeTree answers no {ref.name!r}")

    def settings_explain(self, ref: Any, entity_id: str | None = None) -> Any:
        assert ref.name == scheme_key.name, ref.name
        chain = [ORG_ROOT] + ([i for i in self.rows[entity_id].path.split("/") if i] if entity_id else [])
        values: dict[str, Any] = {}
        sources: dict[str, Any] = {}
        for level in chain:
            for name, value in self.values.get(level, {}).items():
                values[name] = value
                sources[name] = SimpleNamespace(level=level, label=level)
        return SimpleNamespace(values=values, sources=sources)


def assert_round_trips(
    naming: Naming,
    rows: Iterable[EntityRow],
    files: Iterable[FileSpec] = (),
    scenes: Iterable[SceneSpec] = (SceneSpec(),),
) -> None:
    """For each entity: its folder names it back; each file spec gives a name that reads back
    as the spec (``folder`` included: give specs with a ``folder`` only for entities with that
    sub-folder); a name the scheme did not give, below each of the entity's sub-folders, reads
    back as the entity (not a partial match); each scene spec (below top-level entities) reads
    back as the entity and the spec."""
    files, scenes = list(files), list(scenes)
    for row in rows:
        folder = naming.folder(row.id)
        located = naming.entity_of(folder)
        assert (located.entity.id, located.rest) == (row.id, ""), (folder, located)
        for spec in files:
            path = naming.file(row.id, spec)
            located = naming.entity_of(path)
            assert (located.entity.id, located.spec) == (row.id, spec), (path, located)
        chain = naming.chain(row.id)
        for sub_folder in naming.scheme(chain[0].id).sub_folders(chain):
            path = f"{folder}/{sub_folder}/any/not-the-scheme's.bin"
            located = naming.entity_of(path)
            expected = (row.id, (sub_folder, "any"), "not-the-scheme's.bin", False)
            assert (located.entity.id, located.folder, located.name, located.partial) == expected, (path, located)
        if row.parent_id is None:
            continue
        top_level = naming.chain(row.id)[0]
        for spec in scenes:
            segments = naming.scene_path(row.id, spec)
            found, back = naming.entity_of_scene(top_level.id, segments)
            assert (found.id, back) == (row.id, spec), (segments, found, back)
