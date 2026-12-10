"""tgzr.libs.entity_collections: entity collections and views on clients (V3-D66,
entity-collections.md).

- :class:`EntityCollections`: create, read (typed :class:`EntityCollectionContents`), edit one
  level (:class:`EntityCollectionEditor`, one command per ``with`` block), list, rename, delete.
- :class:`EntityViews`: create, read from an entity (:class:`EntityViewContents`), its table,
  list, change criteria and columns.
- :class:`EntityCollectionsService` and :class:`EntityViewsService` (service package) for
  NiceApps, scripts and native apps.
- :mod:`tgzr.libs.entity_collections.testing`: a fake org for a collection type's own tests.

Blocking, Python 3.10 and up, no UI toolkit: it runs inside DCCs and native apps.
"""

from ._version import __version__ as __version__
from .collections import (
    EntityCollectionContents,
    EntityCollectionEditor,
    EntityCollections,
    Member,
    Session,
    fewest_moves,
)
from .errors import (
    AlreadyMember,
    EntityCollectionError,
    EntityCollectionNotFound,
    EntityTypeNotAccepted,
    EntityViewNotFound,
    MemberOutsideRoot,
    NotAMember,
    OrderMismatch,
    SourceNotVisible,
    UnknownEntityCollectionType,
    ViewTooLarge,
    WrongEntityCollectionType,
)
from .items import EntityCollectionAt, EntityViewAt, MemberAt
from .service import (
    SERVICES,
    EntityCollectionsService,
    EntityViewsService,
    SessionEntityCollectionsService,
    SessionEntityViewsService,
)
from .views import EntityViewContents, EntityViews

__all__ = [
    "SERVICES",
    "AlreadyMember",
    "EntityCollectionAt",
    "EntityCollectionContents",
    "EntityCollectionEditor",
    "EntityCollectionError",
    "EntityCollectionNotFound",
    "EntityCollections",
    "EntityCollectionsService",
    "EntityTypeNotAccepted",
    "EntityViewAt",
    "EntityViewContents",
    "EntityViewNotFound",
    "EntityViews",
    "EntityViewsService",
    "Member",
    "MemberAt",
    "MemberOutsideRoot",
    "NotAMember",
    "OrderMismatch",
    "Session",
    "SessionEntityCollectionsService",
    "SessionEntityViewsService",
    "SourceNotVisible",
    "UnknownEntityCollectionType",
    "ViewTooLarge",
    "WrongEntityCollectionType",
    "fewest_moves",
]
