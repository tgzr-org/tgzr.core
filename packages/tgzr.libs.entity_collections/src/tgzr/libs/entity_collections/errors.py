"""The errors of entity collections and views on clients (V3-D66): one class per refusal a
caller handles, read from the org's problem ``reason``."""

from __future__ import annotations

from tgzr.orgs.contract import ProblemError

__all__ = [
    "AlreadyMember",
    "EntityCollectionError",
    "EntityCollectionNotFound",
    "EntityTypeNotAccepted",
    "EntityViewNotFound",
    "MemberOutsideRoot",
    "NotAMember",
    "OrderMismatch",
    "SourceNotVisible",
    "UnknownEntityCollectionType",
    "ViewTooLarge",
    "WrongEntityCollectionType",
    "raise_from",
]


class EntityCollectionError(Exception):
    """A refusal about a collection or a view. ``reason``: the org's stable reason
    (``entity_collections.contract.REASONS``), or None for a client-side one."""

    reason: str | None = None

    def __init__(self, message: str, *, reason: str | None = None) -> None:
        super().__init__(message)
        if reason is not None:
            self.reason = reason


class EntityTypeNotAccepted(EntityCollectionError):
    reason = "entity_type_not_accepted"


class MemberOutsideRoot(EntityCollectionError):
    reason = "member_outside_root"


class AlreadyMember(EntityCollectionError):
    reason = "already_member"


class NotAMember(EntityCollectionError):
    """The entity (or a move's anchor: reason ``anchor_not_a_member``) is not a member at
    that level."""

    reason = "not_a_member"


class OrderMismatch(EntityCollectionError):
    """``order`` was given other entities than the members the level sees (raised before
    sending)."""


class UnknownEntityCollectionType(EntityCollectionError):
    """The type is not installed in the org: install the module providing it."""

    reason = "unknown_collection_type"


class WrongEntityCollectionType(EntityCollectionError):
    """A ref's type is not the collection's."""


class EntityCollectionNotFound(EntityCollectionError):
    reason = "collection_not_found"


class EntityViewNotFound(EntityCollectionError):
    reason = "view_not_found"


class SourceNotVisible(EntityCollectionError):
    """A view reads a collection bound below or beside the view's root."""

    reason = "source_not_visible"


class ViewTooLarge(EntityCollectionError):
    reason = "view_too_large"


_BY_REASON: dict[str, type[EntityCollectionError]] = {
    "entity_type_not_accepted": EntityTypeNotAccepted,
    "member_outside_root": MemberOutsideRoot,
    "already_member": AlreadyMember,
    "not_a_member": NotAMember,
    "anchor_not_a_member": NotAMember,
    "unknown_collection_type": UnknownEntityCollectionType,
    "type_not_installed": UnknownEntityCollectionType,
    "collection_not_found": EntityCollectionNotFound,
    "view_not_found": EntityViewNotFound,
    "source_not_visible": SourceNotVisible,
    "view_too_large": ViewTooLarge,
}


def raise_from(error: ProblemError, *, not_found: type[EntityCollectionError] | None = None) -> None:
    """Raise the :class:`EntityCollectionError` for an org refusal that carries a ``reason``
    (a 404 is ``not_found`` when given: a deleted collection or view); any other problem is
    raised as it came."""
    reason = error.problem.get("reason")
    if isinstance(reason, str) and reason:
        cls = _BY_REASON.get(reason, EntityCollectionError)
        raise cls(str(error), reason=reason) from error
    if not_found is not None and error.status == 404:
        raise not_found(str(error)) from error
    raise error
