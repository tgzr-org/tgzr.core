"""Errors raised by the event store. Each message says what to do next."""

from __future__ import annotations

__all__ = [
    "AggregateNotFound",
    "ConcurrencyError",
    "EventStoreError",
    "IdempotencyKeyReused",
    "SubjectErased",
    "UnknownFollower",
]


class EventStoreError(Exception):
    """Base class of the event store's errors."""


class ConcurrencyError(EventStoreError):
    """Another writer appended to the same stream first (optimistic concurrency),
    or a follower's checkpoint moved under us. Reload and retry (HTTP 409)."""


class LogChanged(ConcurrencyError):
    """What a command was decided from (``AppendBatch.unchanged``) is no longer the end of the log:
    decide again."""


class IdempotencyKeyReused(EventStoreError):
    """The idempotency key was already used by this principal for a different
    request. Use a new key for a new request."""

    def __init__(self, principal: str, key: str):
        super().__init__(
            f"idempotency key {key!r} was already used by {principal!r} for a different request; "
            "send a new Idempotency-Key for a new request"
        )
        self.principal = principal
        self.key = key


class AggregateNotFound(EventStoreError):
    """No stream with this type and id exists."""


class SubjectErased(EventStoreError):
    """Personal data cannot be written for a data subject that was erased (D29)."""


class UnknownFollower(EventStoreError):
    """No follower with this name is registered."""
