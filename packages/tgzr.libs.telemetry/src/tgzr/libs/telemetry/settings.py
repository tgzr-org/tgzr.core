"""Telemetry settings: flag > environment variable > ``.env`` > default.

Two families of environment variables:

* the **standard** OpenTelemetry ones, read under their own names:
  ``OTEL_EXPORTER_OTLP_ENDPOINT``, ``OTEL_SDK_DISABLED``, ``OTEL_TRACES_EXPORTER``,
  ``OTEL_METRICS_EXPORTER``, ``OTEL_LOGS_EXPORTER``. The OTLP exporters also read
  the other ``OTEL_EXPORTER_OTLP_*`` variables (headers, timeouts, per-signal
  endpoints) themselves, from the process environment only;
* **tgzr** ones, prefixed ``TGZR_TELEMETRY_``: ``TGZR_TELEMETRY_METRICS_ENABLED``.

A "flag" is a keyword passed to the constructor: ``TelemetrySettings(otlp_endpoint=None)``
wins over the environment.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ExporterChoice = Literal["otlp", "none"]


class TelemetrySettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TGZR_TELEMETRY_",
        env_file=".env",
        extra="ignore",
        populate_by_name=True,
    )

    otlp_endpoint: str | None = Field(
        default=None,
        validation_alias="OTEL_EXPORTER_OTLP_ENDPOINT",
        description="Base OTLP/HTTP endpoint (e.g. http://collector:4318). Unset: nothing is exported.",
    )
    sdk_disabled: bool = Field(
        default=False,
        validation_alias="OTEL_SDK_DISABLED",
        description="Standard kill switch: no exporter, no reader, no log bridge.",
    )
    traces_exporter: ExporterChoice = Field(
        default="otlp", validation_alias="OTEL_TRACES_EXPORTER", description="'none' turns trace export off."
    )
    metrics_exporter: ExporterChoice = Field(
        default="otlp", validation_alias="OTEL_METRICS_EXPORTER", description="'none' turns metric export off."
    )
    logs_exporter: ExporterChoice = Field(
        default="otlp", validation_alias="OTEL_LOGS_EXPORTER", description="'none' turns log export off."
    )
    metrics_enabled: bool = Field(
        default=False,
        description="Keep a Prometheus reader for a /metrics endpoint (needs the [prometheus] extra).",
    )
