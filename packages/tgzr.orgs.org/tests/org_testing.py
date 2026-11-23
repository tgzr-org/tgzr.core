"""Test helpers for tgzr.orgs.org (a unique module name: tests run from the root).

V2's low-level tests created aggregates inside ``command_context(ctx)`` and
called ``store.save(agg)``. V3 records who acted through an
:class:`~tgzr.orgs.eventstore.AppendContext` passed to the store. To keep those
tests readable, ``command_context`` here sets a test-only default context that
:meth:`TestStore.save` uses. Production code never does this: the command bus
builds the context.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from tgzr.orgs.eventstore import AppendContext, EventStore, OrgAggregate, Tracking

_ctx: ContextVar[AppendContext | None] = ContextVar("tgzr_test_ctx", default=None)


@contextmanager
def command_context(ctx: AppendContext) -> Iterator[AppendContext]:
    token = _ctx.set(ctx)
    try:
        yield ctx
    finally:
        _ctx.reset(token)


class TestStore(EventStore):
    """An EventStore with V2's ``save(*aggregates)`` for tests."""

    __test__ = False  # not a pytest test class

    def save(self, *aggregates: OrgAggregate, tracking: Tracking | None = None, **kw: Any) -> int:
        ctx = kw.pop("context", None) or _ctx.get()
        if ctx is None:
            raise RuntimeError("TestStore.save needs a command_context() or context=")
        return self.append_aggregates(*aggregates, context=ctx, tracking=tracking).position
