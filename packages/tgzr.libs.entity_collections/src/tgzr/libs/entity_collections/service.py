"""``EntityCollectionsService`` and ``EntityViewsService``: collections and views for
NiceApps, scripts and native apps (V3-D66).

::

    cols = current.service(EntityCollectionsService)        # a script or a native app
    contents = cols.get(cols.ref(review, collection_id), at=shot_id)

    views = app.require(EntityViewsService)                  # a NiceApp: it blocks (org queries)
    rows = await run.io_bound(views.get().get, view_ref, at=seq_id)

This package's service package provides both to scripts, DCCs and native apps with the
provider's org session; the Entity Collections app provides them in the client (with caches
following the org's events).
"""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Sequence
from typing import Any, TypeVar

from pydantic import BaseModel
from tgzr.libs.services import Provide, Service, ServicePackage, ServicePriority
from tgzr.orgs.modules.entity_collections.contract import (
    EntityCollectionRef,
    EntityCollectionType,
    EntityViewCriteria,
    EntityViewRef,
    LevelChange,
    LevelRow,
    ListedRow,
    TypeRow,
    ViewColumn,
    ViewTable,
)

from .collections import EntityCollectionContents, EntityCollectionEditor, EntityCollections, EntityLike
from .errors import EntityCollectionError
from .views import EntityViewContents, EntityViews

A = TypeVar("A", bound=BaseModel)
M = TypeVar("M", bound=BaseModel)

__all__ = [
    "SERVICES",
    "EntityCollectionsService",
    "EntityViewsService",
    "SessionEntityCollectionsService",
    "SessionEntityViewsService",
]


def _session(service: Service) -> Any:
    session = service.provider.context.session
    if session is None:
        raise EntityCollectionError("no org session: entity collections need one (start from the desktop or the agent)")
    return session


class EntityCollectionsService(Service):
    """:class:`EntityCollections`' methods (create, get, edit, list...): every one asks the
    org, blocking. Errors are :class:`EntityCollectionError`."""

    @abstractmethod
    def collections(self) -> EntityCollections:
        """The :class:`EntityCollections` of the provider's org session."""

    def types(self) -> list[TypeRow]:
        return self.collections().types()

    def ref(self, collection_type: EntityCollectionType[A, M], collection_id: str) -> EntityCollectionRef[A, M]:
        return collection_type.ref(collection_id)

    def create(self, collection_type: EntityCollectionType[A, M], **kw: Any) -> EntityCollectionRef[A, M]:
        return self.collections().create(collection_type, **kw)

    def get(self, ref: EntityCollectionRef[A, M], *, at: EntityLike) -> EntityCollectionContents[A, M]:
        return self.collections().get(ref, at=at)

    def get_untyped(self, collection_id: str, *, at: EntityLike) -> EntityCollectionContents[Any, Any]:
        return self.collections().get_untyped(collection_id, at=at)

    def edit(self, ref: EntityCollectionRef[A, M], *, at: EntityLike) -> EntityCollectionEditor[A, M]:
        return self.collections().edit(ref, at=at)

    def levels(self, ref: EntityCollectionRef[Any, Any], *, at: EntityLike) -> list[LevelRow]:
        return self.collections().levels(ref, at=at)

    def level_history(self, ref: EntityCollectionRef[Any, Any], *, at: EntityLike) -> list[LevelChange]:
        return self.collections().level_history(ref, at=at)

    def list(self, **kw: Any) -> list[EntityCollectionRef[Any, Any]]:
        return self.collections().list(**kw)

    def listed(self, **kw: Any) -> list[ListedRow]:
        return self.collections().listed(**kw)

    def rename(self, ref: EntityCollectionRef[Any, Any], name: str, description: str = "") -> None:
        self.collections().rename(ref, name, description)

    def delete(self, ref: EntityCollectionRef[Any, Any]) -> None:
        self.collections().delete(ref)


class EntityViewsService(Service):
    """:class:`EntityViews` (create, get, table, list...): every method asks the org,
    blocking. Errors are :class:`EntityCollectionError`."""

    @abstractmethod
    def views(self) -> EntityViews:
        """The :class:`EntityViews` of the provider's org session."""

    def ref(self, view_id: str) -> EntityViewRef:
        return EntityViewRef(view_id)

    def create(self, **kw: Any) -> EntityViewRef:
        return self.views().create(**kw)

    def get(self, ref: EntityViewRef, *, at: EntityLike) -> EntityViewContents:
        return self.views().get(ref, at=at)

    def table(
        self,
        ref: EntityViewRef,
        *,
        at: EntityLike,
        columns: Sequence[ViewColumn] | None = None,
        group_by: Sequence[ViewColumn] | None = None,
    ) -> ViewTable:
        return self.views().table(ref, at=at, columns=columns, group_by=group_by)

    def list(self, **kw: Any) -> list[EntityViewRef]:
        return self.views().list(**kw)

    def listed(self, **kw: Any) -> list[ListedRow]:
        return self.views().listed(**kw)

    def rename(self, ref: EntityViewRef, name: str, description: str = "") -> None:
        self.views().rename(ref, name, description)

    def set_criteria(self, ref: EntityViewRef, criteria: EntityViewCriteria) -> None:
        self.views().set_criteria(ref, criteria)

    def set_columns(self, ref: EntityViewRef, columns: Sequence[ViewColumn]) -> None:
        self.views().set_columns(ref, columns)

    def set_group_by(self, ref: EntityViewRef, group_by: Sequence[ViewColumn]) -> None:
        self.views().set_group_by(ref, group_by)

    def delete(self, ref: EntityViewRef) -> None:
        self.views().delete(ref)


class SessionEntityCollectionsService(EntityCollectionsService):
    """Over the provider's org session, read at each call (the client's may change)."""

    _collections: EntityCollections | None = None

    def collections(self) -> EntityCollections:
        session = _session(self)
        if self._collections is None or self._collections.session is not session:
            self._collections = EntityCollections(session)
        return self._collections


class SessionEntityViewsService(EntityViewsService):
    """Over the provider's org session, read at each call."""

    _views: EntityViews | None = None

    def views(self) -> EntityViews:
        session = _session(self)
        if self._views is None or self._views.session is not session:
            self._views = EntityViews(session)
        return self._views


SERVICES = ServicePackage(
    "tgzr.libs.entity_collections",
    provides=(
        Provide(EntityCollectionsService, SessionEntityCollectionsService, ServicePriority.DEFAULT),
        Provide(EntityViewsService, SessionEntityViewsService, ServicePriority.DEFAULT),
    ),
    runtimes=("script", "dcc", "app"),  # the client's come from the Entity Collections app (cached)
)
