"""Context objects handed to module code (spec: rule 2).

Modules reach the org only through these, scoped to their namespace:
loading their own aggregates, reading the public event log, their own
configuration, a read-only connection for queries, and (in reactions)
dispatching commands to their own aggregates.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, TypeVar

from pydantic import BaseModel
from sqlalchemy import Connection
from tgzr.orgs.eventstore import EventFilter, StoredEvent

if TYPE_CHECKING:
    from tgzr.orgs.org.auth import Principal
    from tgzr.orgs.org.bus import CommandBus

A = TypeVar("A")


class OwnershipError(Exception):
    """A module tried to act on an aggregate type it does not own (spec: rule 1)."""


class ModuleContext:
    def __init__(self, namespace: str, bus: CommandBus, config: dict[str, Any]):
        self.namespace = namespace
        self._bus = bus
        self.config = dict(config)
        # Set by the Org once followers exist.
        self._projections: Any = None
        self._read_engine: Any = None
        # The Org itself, for tgzr.orgs.org's built-in modules only (D46).
        self.org: Any = None

    def _own_projection(self, name: str) -> None:
        if not name.startswith(self.namespace + "."):
            raise OwnershipError(f"module {self.namespace!r} may not use projection {name!r}")

    def wait_for_projection(self, name: str, position: int, timeout: float = 10.0) -> bool:
        """Block until one of this module's projections reached ``position``."""
        self._own_projection(name)
        return self._projections.get(name).wait_for(position, timeout)

    def read_connection(self) -> Any:
        """Read-only connection (context manager) for this module's own tables."""
        return self._read_engine.connect()

    def load(self, aggregate_cls: type[A], aggregate_id: str) -> A:
        topic = getattr(aggregate_cls, "TOPIC", "")
        if not topic.startswith(self.namespace + "."):
            raise OwnershipError(
                f"module {self.namespace!r} may not load {topic!r}; read its events or projections instead"
            )
        return self._bus.store.load(aggregate_cls, aggregate_id)

    def read_events(self, after: int = 0, limit: int = 100, filter: EventFilter | None = None) -> Sequence[StoredEvent]:
        return self._bus.store.read(after=after, limit=limit, filter=filter)


class CommandCtx:
    def __init__(self, module: ModuleContext, principal: Principal):
        self.module = module
        self.principal = principal

    @property
    def actor(self) -> str:
        return self.principal.actor

    @property
    def config(self) -> dict[str, Any]:
        return self.module.config

    def load(self, aggregate_cls: type[A], aggregate_id: str) -> A:
        return self.module.load(aggregate_cls, aggregate_id)


class QueryCtx:
    def __init__(self, module: ModuleContext, principal: Principal, conn: Connection):
        self.module = module
        self.principal = principal
        self.conn = conn  # read-only

    @property
    def config(self) -> dict[str, Any]:
        return self.module.config

    def visible(self, col: Any, permission: str, object_type: str = "entity") -> Any:
        """A WHERE clause keeping the rows whose ``col`` (object ids without the
        ``<type>:`` prefix) names an object the caller may use ``permission`` on.

        True for a caller whose org roles grant the permission (M3's transitional
        rule, see ``Org.decide``) or who is an org admin; otherwise one indexed
        probe of the closure index per row.
        """
        from sqlalchemy import false, true

        org = getattr(self.module, "org", None) or getattr(self.module, "_org", None)
        if self.principal.allows(permission):
            return true()
        if org is None or self.principal.kind == "system":
            return false()
        sets = org.subject_sets(self.conn, self.principal)
        index = org.access_index
        admin = index.is_admin(self.conn, sets)
        return index.visible_filter(col, object_type, permission, sets, org.bindings(self.conn), admin=admin)


class ReactionCtx:
    """Commands dispatched here are saved together with the reaction's
    position, in one transaction, after the handler returns."""

    def __init__(self, module: ModuleContext, principal: Principal, event: StoredEvent):
        self.module = module
        self.principal = principal
        self.event = event
        self._pending: list[Any] = []

    @property
    def config(self) -> dict[str, Any]:
        return self.module.config

    def load(self, aggregate_cls: type[A], aggregate_id: str) -> A:
        return self.module.load(aggregate_cls, aggregate_id)

    def dispatch(
        self,
        aggregate_type: str,
        command: str,
        payload: BaseModel | dict[str, Any] | None = None,
        aggregate_id: str | None = None,
    ) -> str:
        """Run one of this module's commands. Returns the aggregate id."""
        res = self.module._bus.execute(
            self.principal,
            aggregate_type,
            command,
            payload or {},
            aggregate_id,
            issuer_module=self.module.namespace,
            buffer=self._pending,
        )
        return res.aggregate_id
