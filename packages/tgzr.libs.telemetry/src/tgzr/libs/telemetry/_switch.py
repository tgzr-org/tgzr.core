"""Switching providers: the objects installed once as the OpenTelemetry globals.

The OpenTelemetry API lets a process set its global tracer and meter providers
only once. ``setup_telemetry`` may run more than once (tests, an app factory
called twice), so the globals are these switching providers, set on the first
install, and every tracer, meter and instrument they hand out forwards to the
*current* SDK providers. Installing a new :class:`~tgzr.libs.telemetry.Telemetry`
swaps the target: tracers and instruments created at import time follow.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Sequence
from typing import Any

from opentelemetry import metrics, trace
from opentelemetry.context import Context
from opentelemetry.metrics import (
    CallbackT,
    Counter,
    Histogram,
    Instrument,
    Meter,
    MeterProvider,
    NoOpMeterProvider,
    ObservableCounter,
    ObservableGauge,
    ObservableUpDownCounter,
    UpDownCounter,
    _Gauge,
)
from opentelemetry.trace import Span, SpanKind, Tracer, TracerProvider
from opentelemetry.util._decorator import _agnosticcontextmanager
from opentelemetry.util.types import Attributes

_NOOP_TRACER_PROVIDER = trace.NoOpTracerProvider()
_NOOP_METER_PROVIDER = NoOpMeterProvider()


class _Targets:
    """The SDK providers the switching providers forward to (no-op until set)."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.tracer_provider: TracerProvider = _NOOP_TRACER_PROVIDER
        self.meter_provider: MeterProvider = _NOOP_METER_PROVIDER
        self.meters: list[_SwitchMeter] = []


TARGETS = _Targets()


def switch_to(tracer_provider: TracerProvider | None, meter_provider: MeterProvider | None) -> None:
    """Point every switching tracer, meter and instrument at these providers (None: no-op)."""
    with TARGETS.lock:
        TARGETS.tracer_provider = tracer_provider or _NOOP_TRACER_PROVIDER
        TARGETS.meter_provider = meter_provider or _NOOP_METER_PROVIDER
        for meter in TARGETS.meters:
            meter.rebind(TARGETS.meter_provider)


# -- traces -------------------------------------------------------------------


class SwitchTracerProvider(TracerProvider):
    def get_tracer(
        self,
        instrumenting_module_name: str,
        instrumenting_library_version: str | None = None,
        schema_url: str | None = None,
        attributes: Attributes = None,
    ) -> Tracer:
        return _SwitchTracer(instrumenting_module_name, instrumenting_library_version, schema_url, attributes)


class _SwitchTracer(Tracer):
    def __init__(self, name: str, version: str | None, schema_url: str | None, attributes: Attributes) -> None:
        self._args = (name, version, schema_url, attributes)
        self._cache: tuple[TracerProvider, Tracer] | None = None

    def _real(self) -> Tracer:
        provider = TARGETS.tracer_provider
        cache = self._cache
        if cache is not None and cache[0] is provider:
            return cache[1]
        tracer = provider.get_tracer(*self._args)
        self._cache = (provider, tracer)
        return tracer

    def start_span(
        self,
        name: str,
        context: Context | None = None,
        kind: SpanKind = SpanKind.INTERNAL,
        attributes: Attributes = None,
        links: Any = None,
        start_time: int | None = None,
        record_exception: bool = True,
        set_status_on_exception: bool = True,
    ) -> Span:
        return self._real().start_span(
            name, context, kind, attributes, links, start_time, record_exception, set_status_on_exception
        )

    @_agnosticcontextmanager
    def start_as_current_span(
        self,
        name: str,
        context: Context | None = None,
        kind: SpanKind = SpanKind.INTERNAL,
        attributes: Attributes = None,
        links: Any = None,
        start_time: int | None = None,
        record_exception: bool = True,
        set_status_on_exception: bool = True,
        end_on_exit: bool = True,
    ) -> Iterator[Span]:
        with self._real().start_as_current_span(
            name,
            context,
            kind,
            attributes,
            links,
            start_time,
            record_exception,
            set_status_on_exception,
            end_on_exit,
        ) as span:
            yield span


# -- metrics ------------------------------------------------------------------


class SwitchMeterProvider(MeterProvider):
    def get_meter(
        self,
        name: str,
        version: str | None = None,
        schema_url: str | None = None,
        attributes: Attributes = None,
    ) -> Meter:
        with TARGETS.lock:
            meter = _SwitchMeter(name, version, schema_url)
            meter.rebind(TARGETS.meter_provider)
            TARGETS.meters.append(meter)
            return meter


class _Binding:
    """One instrument's recipe: re-created on each provider switch."""

    def __init__(self, factory: Callable[[Meter], Any]) -> None:
        self.factory = factory
        self.real: Any = None

    def bind(self, meter: Meter) -> None:
        self.real = self.factory(meter)


class _SwitchMeter(Meter):
    def __init__(self, name: str, version: str | None, schema_url: str | None) -> None:
        super().__init__(name, version=version, schema_url=schema_url)
        self._bindings: list[_Binding] = []
        self._real: Meter = _NOOP_METER_PROVIDER.get_meter(name)

    def rebind(self, provider: MeterProvider) -> None:
        self._real = provider.get_meter(self._name, self._version, self._schema_url)
        for binding in self._bindings:
            binding.bind(self._real)

    def _add(self, factory: Callable[[Meter], Any]) -> _Binding:
        with TARGETS.lock:
            binding = _Binding(factory)
            binding.bind(self._real)
            self._bindings.append(binding)
            return binding

    def create_counter(self, name: str, unit: str = "", description: str = "") -> Counter:
        return _Counter(self._add(lambda m: m.create_counter(name, unit, description)), name, unit, description)

    def create_up_down_counter(self, name: str, unit: str = "", description: str = "") -> UpDownCounter:
        binding = self._add(lambda m: m.create_up_down_counter(name, unit, description))
        return _UpDownCounter(binding, name, unit, description)

    def create_histogram(
        self,
        name: str,
        unit: str = "",
        description: str = "",
        *,
        explicit_bucket_boundaries_advisory: Sequence[float] | None = None,
    ) -> Histogram:
        binding = self._add(
            lambda m: m.create_histogram(
                name, unit, description, explicit_bucket_boundaries_advisory=explicit_bucket_boundaries_advisory
            )
        )
        return _Histogram(binding, name, unit, description)

    def create_gauge(self, name: str, unit: str = "", description: str = "") -> _Gauge:
        return _SyncGauge(self._add(lambda m: m.create_gauge(name, unit, description)), name, unit, description)

    def create_observable_counter(
        self, name: str, callbacks: Sequence[CallbackT] | None = None, unit: str = "", description: str = ""
    ) -> ObservableCounter:
        self._add(lambda m: m.create_observable_counter(name, callbacks, unit, description))
        return _ObservableCounter(name, callbacks, unit, description)

    def create_observable_gauge(
        self, name: str, callbacks: Sequence[CallbackT] | None = None, unit: str = "", description: str = ""
    ) -> ObservableGauge:
        self._add(lambda m: m.create_observable_gauge(name, callbacks, unit, description))
        return _ObservableGauge(name, callbacks, unit, description)

    def create_observable_up_down_counter(
        self, name: str, callbacks: Sequence[CallbackT] | None = None, unit: str = "", description: str = ""
    ) -> ObservableUpDownCounter:
        self._add(lambda m: m.create_observable_up_down_counter(name, callbacks, unit, description))
        return _ObservableUpDownCounter(name, callbacks, unit, description)


class _Sync(Instrument):
    def __init__(self, binding: _Binding, name: str, unit: str = "", description: str = "") -> None:
        self._binding = binding
        self.name, self.unit, self.description = name, unit, description


class _Counter(_Sync, Counter):
    def add(self, amount: float, attributes: Attributes = None, context: Context | None = None) -> None:
        self._binding.real.add(amount, attributes, context)


class _UpDownCounter(_Sync, UpDownCounter):
    def add(self, amount: float, attributes: Attributes = None, context: Context | None = None) -> None:
        self._binding.real.add(amount, attributes, context)


class _Histogram(_Sync, Histogram):
    def record(self, amount: float, attributes: Attributes = None, context: Context | None = None) -> None:
        self._binding.real.record(amount, attributes, context)


class _SyncGauge(_Sync, _Gauge):
    def set(self, amount: float, attributes: Attributes = None, context: Context | None = None) -> None:
        self._binding.real.set(amount, attributes, context)


class _Observable(Instrument):
    """Handle for an observable instrument: its callbacks run on whichever provider is current."""

    def __init__(
        self, name: str, callbacks: Sequence[CallbackT] | None = None, unit: str = "", description: str = ""
    ) -> None:
        self.name, self.unit, self.description = name, unit, description


class _ObservableCounter(_Observable, ObservableCounter):
    pass


class _ObservableGauge(_Observable, ObservableGauge):
    pass


class _ObservableUpDownCounter(_Observable, ObservableUpDownCounter):
    pass


_installed = False


def install_globals() -> None:
    """Set the switching providers as the OpenTelemetry globals, once per process.

    If another library already set a global provider, OpenTelemetry keeps it and
    logs a warning; our own ``get_tracer``/``get_meter`` still follow the switch.
    """
    global _installed
    with TARGETS.lock:
        if _installed:
            return
        _installed = True
        if not isinstance(trace.get_tracer_provider(), SwitchTracerProvider):
            trace.set_tracer_provider(SWITCH_TRACER_PROVIDER)
        if not isinstance(metrics.get_meter_provider(), SwitchMeterProvider):
            metrics.set_meter_provider(SWITCH_METER_PROVIDER)


SWITCH_TRACER_PROVIDER = SwitchTracerProvider()
SWITCH_METER_PROVIDER = SwitchMeterProvider()
