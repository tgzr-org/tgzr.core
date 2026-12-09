"""Entities in a Blender scene, named by the top-level entity's naming scheme (V3-D64, naming.md).

A scene path (``NamingService.scene_path``) is nested collections under the scene's
collection, one per segment::

    naming = ctx.service(NamingService)
    coll = collection_for(naming, bob_id, SceneSpec(instance="2"))   # finds or creates
    entity, spec = entity_of(naming, top_level_id, coll)                # and back

A collection's name is its segment. Blender names are unique in a file and at most
:data:`MAX_NAME_BYTES`: a longer segment is :class:`~tgzr.libs.naming.Unnameable`, and a name
already used elsewhere in the file is an error. Blender would add ``.001``, which could not
be read back. ``bpy`` is imported when a function runs, so this module imports without
Blender.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol

from tgzr.libs.naming import NamingError, SceneSpec, Unnameable
from tgzr.orgs.contract.builtins.entities import EntityRow

__all__ = ["MAX_NAME_BYTES", "NameTaken", "SceneNaming", "collection_for", "entity_of", "scene_segments"]

MAX_NAME_BYTES = 255  # Blender 5 (63 before 5.0)


class NameTaken(NamingError):
    """A collection the scene path needs has a name used elsewhere in the file."""


class SceneNaming(Protocol):
    """What these functions need: ``NamingService`` or ``tgzr.libs.naming.Naming``."""

    def scene_path(self, entity_id: str, spec: SceneSpec | None = None) -> tuple[str, ...]: ...

    def entity_of_scene(self, top_level_id: str, segments: Sequence[str]) -> tuple[EntityRow, SceneSpec]: ...


def _bpy() -> Any:
    import bpy  # pyright: ignore[reportMissingImports]

    return bpy


def _check(segment: str) -> str:
    if len(segment.encode("utf-8")) > MAX_NAME_BYTES:
        raise Unnameable(f"{segment!r} is longer than Blender's {MAX_NAME_BYTES} bytes for a name")
    return segment


def collection_for(
    naming: SceneNaming, entity_id: str, spec: SceneSpec | None = None, *, scene: Any = None, data: Any = None
) -> Any:
    """The entity's collection in ``scene`` (default: the current one), creating the missing
    collections of its scene path. ``data``: ``bpy.data`` (tests give a fake)."""
    segments = [_check(s) for s in naming.scene_path(entity_id, spec)]
    if scene is None or data is None:
        bpy = _bpy()
        scene = scene if scene is not None else bpy.context.scene
        data = data if data is not None else bpy.data
    parent = scene.collection
    for i, name in enumerate(segments):
        child = next((c for c in parent.children if c.name == name), None)
        if child is None:
            if data.collections.get(name) is not None:
                where = "/".join(segments[: i + 1])
                raise NameTaken(
                    f"{where}: a collection named {name!r} is already elsewhere in this file (Blender names are "
                    "unique in a file): rename or move it"
                )
            child = data.collections.new(name)
            parent.children.link(child)
        parent = child
    return parent


def scene_segments(collection: Any, *, scene: Any = None) -> tuple[str, ...]:
    """The names from the scene's collection down to ``collection``; :class:`NamingError` when
    it is not under the scene's collection."""
    root = (scene if scene is not None else _bpy().context.scene).collection

    def walk(parent: Any, trail: tuple[str, ...]) -> tuple[str, ...] | None:
        for child in parent.children:
            here = (*trail, child.name)
            if child == collection:
                return here
            found = walk(child, here)
            if found is not None:
                return found
        return None

    found = walk(root, ())
    if found is None:
        raise NamingError(f"collection {collection.name!r} is not in the scene")
    return found


def entity_of(
    naming: SceneNaming, top_level_id: str, collection: Any, *, scene: Any = None
) -> tuple[EntityRow, SceneSpec]:
    """The entity and spec a collection stands for, under ``top_level_id``, the id of the open file's top-level entity."""
    return naming.entity_of_scene(top_level_id, scene_segments(collection, scene=scene))
