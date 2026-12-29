"""Module reactions on the generic log follower (V3-D6, D24).

A reaction consumes other modules' events and issues commands on its own
module's aggregates. Each one runs as a :class:`tgzr.orgs.eventstore.Reaction`
follower: for each event, the commands the handler dispatches are appended in
ONE transaction together with the reaction's checkpoint, so a crash at any
point never duplicates effects. Only the reaction's event types are read
(SQL filter). A poison event is retried with backoff, then parked in
``dead_letters`` and the reaction continues (``tgzr.orgs.org followers``).
"""

from __future__ import annotations

from collections.abc import Sequence

from tgzr.orgs.eventstore import AppendContext, EventFilter, Reaction, ReactionTx, StoredEvent
from tgzr.orgs.org.auth import Principal
from tgzr.orgs.org.bus import CommandBus
from tgzr.orgs.org.modules.api import ReactionSpec
from tgzr.orgs.org.modules.context import ReactionCtx
from tgzr.orgs.org.projections import ProjectionManager

__all__ = ["ReactionFollower", "ReactionManager", "reaction_principal"]


def reaction_principal(spec: ReactionSpec) -> Principal:
    # Acts as the module itself: may run any of ITS commands, nothing else.
    return Principal(
        issuer="org",
        subject=f"reaction:{spec.module}.{spec.name}",
        app="org",
        permissions=frozenset({f"{spec.module}:*"}),
        kind="system",
    )


class ReactionFollower(Reaction):
    """Runs a module reaction (``@module.reaction``) as a log follower."""

    def __init__(self, bus: CommandBus, spec: ReactionSpec, batch_size: int = 100):
        self.bus = bus
        self.spec = spec
        self.name = spec.follower_name
        self.module = spec.module
        self.filter = EventFilter.of(event_types=spec.event_types)
        self.batch_size = batch_size
        self.principal = reaction_principal(spec)

    @property
    def actor(self) -> str:
        return self.principal.actor

    def context_for(self, event: StoredEvent) -> AppendContext:
        return AppendContext(
            actor=self.principal.actor,
            module=self.spec.module,
            app=self.principal.app,
            correlation_id=event.correlation_id,
            causation_id=event.event_id,
        )

    def handle(self, tx: ReactionTx, events: Sequence[StoredEvent]) -> None:
        for ev in events:
            ctx = ReactionCtx(self.bus.module_context(self.spec.module), self.principal, ev)
            self.spec.handler(ctx, ev)
            tx.save(*ctx._pending)
            tx.unchanged.extend(ctx._unchanged)


class ReactionManager(ProjectionManager):
    """The reaction followers, through the V2 manager interface."""
