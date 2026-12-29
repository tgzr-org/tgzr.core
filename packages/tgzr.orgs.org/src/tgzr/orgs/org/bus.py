"""Command and query buses: the single place where the policy check runs.

No HTTP route, reaction or CLI call reaches a module handler except through
:meth:`CommandBus.execute`, :meth:`QueryBus.run` or :meth:`PageBus.render`,
and each checks ``spec.permission`` before the handler (``Org.decide``, on the
object the spec names; a system principal by its own permissions).
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any

from opentelemetry import metrics, trace
from pydantic import BaseModel
from sqlalchemy import Engine
from tgzr.orgs.eventstore import (
    AggregateNotFound,
    AppendContext,
    ConcurrencyError,
    EventStore,
    Idempotency,
    LogChanged,
    OrgAggregate,
    Unchanged,
)
from tgzr.orgs.org.auth import Forbidden, Principal
from tgzr.orgs.org.modules.api import CommandRejected
from tgzr.orgs.org.modules.context import CommandCtx, ModuleContext, OwnershipError, QueryCtx
from tgzr.orgs.org.modules.loader import ModuleRegistry
from tgzr.orgs.org.projections import ProjectionManager

_tracer = trace.get_tracer("tgzr.orgs.org")
_command_duration = metrics.get_meter("tgzr.orgs.org").create_histogram(
    "tgzr.command.duration", unit="s", description="Command handling time, by command and outcome"
)


# How often a command is decided again when others keep changing what it was decided from.
DECIDE_AGAIN = 20


class UnknownCommand(Exception):
    pass


class UnknownQuery(Exception):
    pass


class ProjectionLagging(Exception):
    """min_position not reached within the read-your-writes timeout."""


@dataclass(frozen=True)
class CommandResult:
    aggregate_id: str
    position: int
    command_id: str = ""
    events: tuple[str, ...] = ()
    replayed: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


def request_hash(
    aggregate_type: str, command: str, aggregate_id: str | None, expected_version: int | None, payload: Any
) -> str:
    """What an idempotency key stands for: the whole request, canonical JSON (V3-D7)."""
    body = payload.model_dump(mode="json") if isinstance(payload, BaseModel) else payload
    canonical = json.dumps(
        {
            "command": f"{aggregate_type}.{command}",
            "aggregate_id": aggregate_id,
            "expected_version": expected_version,
            "payload": body,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


class CommandBus:
    def __init__(self, store: EventStore, registry: ModuleRegistry, module_config: dict[str, dict]):
        self.store = store
        self.registry = registry
        self._contexts = {ns: ModuleContext(ns, self, module_config.get(ns, {})) for ns in registry.modules}

    def module_context(self, namespace: str) -> ModuleContext:
        return self._contexts[namespace]

    def execute(
        self,
        principal: Principal,
        aggregate_type: str,
        command: str,
        payload: BaseModel | dict[str, Any],
        aggregate_id: str | None = None,
        *,
        issuer_module: str | None = None,
        buffer: list[Any] | None = None,
        unchanged: list[Unchanged] | None = None,
        idempotency_key: str | None = None,
        expected_version: int | None = None,
    ) -> CommandResult:
        """Run one command. With ``buffer`` (a reaction), nothing is saved: the aggregate is added to
        it, and what the command was decided from to ``unchanged``; the caller saves them together."""
        name = f"{aggregate_type}/{command}"
        start = time.perf_counter()
        outcome = "error"
        # Attributes: the command, the aggregate type, the principal's kind; never the payload.
        with _tracer.start_as_current_span(f"tgzr.command {name}") as span:
            span.set_attribute("tgzr.command", name)
            span.set_attribute("tgzr.aggregate_type", aggregate_type)
            span.set_attribute("tgzr.principal.kind", "system" if principal.issuer == "org" else "token")
            try:
                for attempt in range(DECIDE_AGAIN + 1):
                    try:
                        result = self._execute(
                            principal,
                            aggregate_type,
                            command,
                            payload,
                            aggregate_id,
                            issuer_module=issuer_module,
                            buffer=buffer,
                            unchanged=unchanged,
                            idempotency_key=idempotency_key,
                            expected_version=expected_version,
                        )
                        break
                    except LogChanged:  # nothing was written: the handler decides from the log as it is now
                        if attempt == DECIDE_AGAIN:
                            raise
                outcome = "replayed" if result.replayed else "ok"
                return result
            finally:
                _command_duration.record(time.perf_counter() - start, {"command": name, "outcome": outcome})

    def _execute(
        self,
        principal: Principal,
        aggregate_type: str,
        command: str,
        payload: BaseModel | dict[str, Any],
        aggregate_id: str | None = None,
        *,
        issuer_module: str | None = None,
        buffer: list[Any] | None = None,
        unchanged: list[Unchanged] | None = None,
        idempotency_key: str | None = None,
        expected_version: int | None = None,
    ) -> CommandResult:
        spec = self.registry.commands.get((aggregate_type, command))
        if spec is None or spec.creates != (aggregate_id is None):
            raise UnknownCommand(f"{aggregate_type}/{command}")
        # Rule 1: only the owning module issues commands to its aggregates.
        if issuer_module is not None and issuer_module != spec.module:
            raise OwnershipError(f"module {issuer_module!r} may not command {aggregate_type!r}")
        model = spec.payload_model
        data = (
            payload
            if isinstance(payload, model)
            else model.model_validate(payload.model_dump() if isinstance(payload, BaseModel) else payload)
        )
        # The central policy check, on the command's object (on=, default org:self).
        cctx = CommandCtx(self._contexts[spec.module], principal, pending=buffer or ())
        # A callable gets the aggregate id (None for a creating command), never the loaded
        # aggregate: the permission is checked before anything is read, so a refusal does
        # not tell whether the aggregate exists.
        obj = spec.on(cctx, data, aggregate_id) if callable(spec.on) else spec.on
        self.check(principal, spec.permission, str(obj))
        idem = None
        if idempotency_key:
            # Scoped to the principal; a replay answers the original result even
            # if the aggregate changed since. A reused key raises IdempotencyKeyReused.
            idem_hash = request_hash(aggregate_type, command, aggregate_id, expected_version, data)
            idem = Idempotency(principal.actor, idempotency_key, idem_hash)
            stored = self.store.check_idempotency(idem)
            if stored is not None:
                return CommandResult(
                    str(stored.response.get("aggregate_id", aggregate_id or "")),
                    stored.position,
                    stored.command_id,
                    stored.event_ids,
                    replayed=True,
                )
        agg_cls = self.registry.aggregates[aggregate_type].cls
        if spec.creates:
            agg = spec.handler(cctx, data)
            if not isinstance(agg, agg_cls):
                raise TypeError(f"{spec.handler.__qualname__} must return a new {aggregate_type}")
        else:
            try:
                agg = self.store.load(agg_cls, aggregate_id)  # type: ignore[arg-type]
            except AggregateNotFound:
                if spec.extends is None:
                    raise
                # An entity extension's stream starts with its first command, on an
                # existing entity of the extended type (V3-D15).
                self._check_extended(spec.extends, str(aggregate_id))
                agg = agg_cls.blank(str(aggregate_id))
            if expected_version is not None and agg.version != expected_version:
                raise ConcurrencyError(
                    f"{aggregate_type} {aggregate_id} is at version {agg.version}, not {expected_version}"
                )
            spec.handler(cctx, agg, data)
        self._check_owned(agg, spec.module)
        if buffer is not None:
            buffer.append(agg)
            if cctx._unchanged:  # pyright: ignore[reportPrivateUsage]
                if unchanged is None:
                    raise RuntimeError(f"{aggregate_type}/{command}: the caller must save what it was decided from")
                unchanged.extend(cctx._unchanged)  # pyright: ignore[reportPrivateUsage]
            return CommandResult(str(agg.id), 0)
        # Who acted is recorded in the event's columns (V3: no contextvar stamping).
        context = AppendContext(actor=principal.actor, module=spec.module, app=principal.app)
        if idem is not None:
            idem = Idempotency(idem.principal, idem.key, idem.request_hash, {"aggregate_id": str(agg.id)})
        result = self.store.append_aggregates(
            agg,
            context=context,
            idempotency=idem,
            unchanged=cctx._unchanged,  # pyright: ignore[reportPrivateUsage]
        )
        return CommandResult(
            str(result.response.get("aggregate_id", agg.id)),
            result.position,
            result.command_id,
            result.event_ids,
            replayed=result.replayed,
        )

    def check(self, principal: Principal, permission: str, obj: str) -> None:
        """The central policy check (overridden by the org once the access index exists)."""
        if self.access_check is not None:
            self.access_check(principal, permission, obj)
        elif not principal.allows(permission):
            raise Forbidden(permission, obj)

    access_check: Any = None  # set by the Org: callable(principal, permission, object) raising Forbidden

    def _check_extended(self, entity_type: str, entity_id: str) -> None:
        """The entity exists and has the extended type (read from its public events)."""
        from tgzr.orgs.eventstore import EventFilter

        created = self.store.read(
            after=0,
            limit=1,
            filter=EventFilter.of(event_types=["entities.Entity.Created"], stream_ids=[entity_id]),
        )
        if not created:
            raise AggregateNotFound(f"no entity {entity_id}")
        if entity_type != "*" and created[0].data.get("type") != entity_type:
            raise CommandRejected(f"entity {entity_id} is a {created[0].data.get('type')}, not a {entity_type}")

    @staticmethod
    def _check_owned(agg: OrgAggregate, module: str) -> None:
        for ev in agg.pending_events:
            topic = type(ev).TOPIC
            if not topic.startswith(module + "."):
                raise OwnershipError(f"module {module!r} produced foreign event {topic!r}")


class QueryBus:
    def __init__(
        self,
        read_engine: Engine,
        registry: ModuleRegistry,
        projections: ProjectionManager,
        commands: CommandBus,
        timeout: float,
    ):
        self.read_engine = read_engine
        self.registry = registry
        self.projections = projections
        self.commands = commands
        self.timeout = timeout

    # The org (set by Org): access_view(conn, principal) and require(..., conn, view),
    # so a query's permission check and its ctx.visible() share one view of the caller.
    access: Any = None

    def run(
        self,
        principal: Principal,
        namespace: str,
        name: str,
        params: BaseModel | dict[str, Any],
        min_position: int | None = None,
    ) -> Any:
        spec = self.registry.queries.get((namespace, name))
        if spec is None:
            raise UnknownQuery(f"{namespace}/{name}")
        model = spec.params_model
        data = params if isinstance(params, model) else model.model_validate(params)
        obj = spec.on(None, data, None) if callable(spec.on) else spec.on
        if self.access is None or min_position:
            # Fail fast, before waiting: the view is computed again after the wait, so the
            # query sees the access changes it waited for.
            self.commands.check(principal, spec.permission, str(obj))
        if min_position:
            names = spec.projections or tuple(self.registry.projections_of(namespace))
            if not self.projections.wait_for(names, min_position, self.timeout):
                raise ProjectionLagging(f"{namespace}/{name} has not reached position {min_position}")
        with self.read_engine.connect() as conn:
            view = None
            if self.access is not None:
                view = self.access.access_view(conn, principal)
                if not min_position:
                    self.access.require(principal, spec.permission, str(obj), conn, view)
            ctx = QueryCtx(self.commands.module_context(namespace), principal, conn, access=view)
            result = spec.handler(ctx, data)
        return spec.validate_result(result)

    def position(self, namespace: str, name: str) -> int:
        """The log position the query's projections have reached (the lowest)."""
        spec = self.registry.queries.get((namespace, name))
        if spec is None:
            raise UnknownQuery(f"{namespace}/{name}")
        names = spec.projections or tuple(self.registry.projections_of(namespace))
        status = self.projections.status()
        positions = [status[n]["position"] for n in names if n in status]
        return min(positions) if positions else 0


class UnknownPage(LookupError):
    pass


class PageBus:
    """Builds module pages (D46): permission check, projections caught up with
    the log (so a page reloaded after a command shows it), then the handler on
    a read-only connection."""

    def __init__(
        self,
        read_engine: Engine,
        registry: ModuleRegistry,
        projections: ProjectionManager,
        commands: CommandBus,
        store: EventStore,
        timeout: float,
    ):
        self.read_engine = read_engine
        self.registry = registry
        self.projections = projections
        self.commands = commands
        self.store = store
        self.timeout = timeout

    access_check: Any = None  # set by the Org: callable(principal, permission, object) raising Forbidden

    def check(self, principal: Principal, permission: str, obj: str = "org:self") -> None:
        if self.access_check is not None:
            self.access_check(principal, permission, obj)
        elif not principal.allows(permission):
            raise Forbidden(permission, obj)

    def render(self, principal: Principal, namespace: str, name: str) -> Any:
        spec = self.registry.pages.get((namespace, name))
        if spec is None:
            raise UnknownPage(f"{namespace}/{name}")
        self.check(principal, spec.permission)
        names = spec.projections or tuple(self.registry.projections_of(namespace))
        head = self.store.max_position()
        if names and head and not self.projections.wait_for(names, head, self.timeout):
            raise ProjectionLagging(f"page {namespace}/{name}: projections have not reached position {head}")
        with self.read_engine.connect() as conn:
            return spec.handler(QueryCtx(self.commands.module_context(namespace), principal, conn))
