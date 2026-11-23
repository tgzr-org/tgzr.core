"""Command and query buses: the single place where the policy check runs.

No HTTP route, reaction or CLI call reaches a module handler except through
:meth:`CommandBus.execute`, :meth:`QueryBus.run` or :meth:`PageBus.render`,
and each calls
``principal.require(spec.permission)`` before the handler.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from opentelemetry import metrics, trace
from pydantic import BaseModel
from sqlalchemy import Engine
from tgzr.orgs.eventstore import AppendContext, EventStore
from tgzr.orgs.org.auth import Principal
from tgzr.orgs.org.domain import OrgAggregate
from tgzr.orgs.org.modules.context import CommandCtx, ModuleContext, OwnershipError, QueryCtx
from tgzr.orgs.org.modules.loader import ModuleRegistry
from tgzr.orgs.org.projections import ProjectionManager

_tracer = trace.get_tracer("tgzr.orgs.org")
_command_duration = metrics.get_meter("tgzr.orgs.org").create_histogram(
    "tgzr.command.duration", unit="s", description="Command handling time, by command and outcome"
)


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
    ) -> CommandResult:
        name = f"{aggregate_type}/{command}"
        start = time.perf_counter()
        outcome = "error"
        # Attributes: the command, the aggregate type, the principal's kind; never the payload.
        with _tracer.start_as_current_span(f"tgzr.command {name}") as span:
            span.set_attribute("tgzr.command", name)
            span.set_attribute("tgzr.aggregate_type", aggregate_type)
            span.set_attribute("tgzr.principal.kind", "system" if principal.issuer == "org" else "token")
            try:
                result = self._execute(
                    principal,
                    aggregate_type,
                    command,
                    payload,
                    aggregate_id,
                    issuer_module=issuer_module,
                    buffer=buffer,
                )
                outcome = "ok"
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
    ) -> CommandResult:
        spec = self.registry.commands.get((aggregate_type, command))
        if spec is None or spec.creates != (aggregate_id is None):
            raise UnknownCommand(f"{aggregate_type}/{command}")
        # Rule 1: only the owning module issues commands to its aggregates.
        if issuer_module is not None and issuer_module != spec.module:
            raise OwnershipError(f"module {issuer_module!r} may not command {aggregate_type!r}")
        # The central policy check.
        principal.require(spec.permission)

        model = spec.payload_model
        data = (
            payload
            if isinstance(payload, model)
            else model.model_validate(payload.model_dump() if isinstance(payload, BaseModel) else payload)
        )
        agg_cls = self.registry.aggregates[aggregate_type].cls
        cctx = CommandCtx(self._contexts[spec.module], principal)
        if spec.creates:
            agg = spec.handler(cctx, data)
            if not isinstance(agg, agg_cls):
                raise TypeError(f"{spec.handler.__qualname__} must return a new {aggregate_type}")
        else:
            agg = self.store.load(agg_cls, aggregate_id)  # type: ignore[arg-type]
            spec.handler(cctx, agg, data)
        self._check_owned(agg, spec.module)
        if buffer is not None:
            buffer.append(agg)
            return CommandResult(str(agg.id), 0)
        # Who acted is recorded in the event's columns (V3: no contextvar stamping).
        context = AppendContext(actor=principal.actor, module=spec.module, app=principal.app)
        result = self.store.append_aggregates(agg, context=context)
        return CommandResult(str(agg.id), result.position)

    @staticmethod
    def _check_owned(agg: OrgAggregate, module: str) -> None:
        for ev in agg._pending_events:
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
        principal.require(spec.permission)
        model = spec.params_model
        data = params if isinstance(params, model) else model.model_validate(params)
        if min_position:
            names = spec.projections or tuple(self.registry.projections_of(namespace))
            if not self.projections.wait_for(names, min_position, self.timeout):
                raise ProjectionLagging(f"{namespace}/{name} has not reached position {min_position}")
        with self.read_engine.connect() as conn:
            return spec.handler(QueryCtx(self.commands.module_context(namespace), principal, conn), data)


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

    def render(self, principal: Principal, namespace: str, name: str) -> Any:
        spec = self.registry.pages.get((namespace, name))
        if spec is None:
            raise UnknownPage(f"{namespace}/{name}")
        principal.require(spec.permission)
        names = spec.projections or tuple(self.registry.projections_of(namespace))
        head = self.store.max_position()
        if names and head and not self.projections.wait_for(names, head, self.timeout):
            raise ProjectionLagging(f"page {namespace}/{name}: projections have not reached position {head}")
        with self.read_engine.connect() as conn:
            return spec.handler(QueryCtx(self.commands.module_context(namespace), principal, conn))
