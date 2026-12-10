"""The items of the Entity Collections app's action contexts (V3-D58, V3-D66): other packages'
actions import them from here, never from the app.

- ``entity_collections.collection_menu``: :class:`EntityCollectionAt`;
- ``entity_collections.view_menu``: :class:`EntityViewAt`;
- ``entity_collections.member_menu``: :class:`MemberAt` (a member of a collection, or an
  entity a view gives).

A collection's members and a view's entities depend on the entity they are seen from: each
item carries it (``at``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from tgzr.orgs.contract.builtins.entities import EntityRef
from tgzr.orgs.modules.entity_collections.contract import EntityCollectionRef, EntityViewRef

__all__ = ["EntityCollectionAt", "EntityViewAt", "MemberAt"]


@dataclass(frozen=True)
class EntityCollectionAt:
    """A collection seen from an entity (its root or below)."""

    collection: EntityCollectionRef[Any, Any]
    at: EntityRef


@dataclass(frozen=True)
class EntityViewAt:
    """A view seen from an entity (its root or below)."""

    view: EntityViewRef
    at: EntityRef


@dataclass(frozen=True)
class MemberAt:
    """An entity of a collection or a view (one of the two), seen from ``at``."""

    entity: EntityRef
    at: EntityRef
    collection: EntityCollectionRef[Any, Any] | None = None
    view: EntityViewRef | None = None
