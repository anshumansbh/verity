"""OpenTelemetry tracing setup.

The provider is created per application instance and passed explicitly to
instrumentations (no global provider), so tests can build many apps safely.
Exporters: none (spans still created, so trace ids reach logs), console, or OTLP/HTTP.
"""

from dataclasses import dataclass

from fastapi import FastAPI
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk.resources import SERVICE_NAME, SERVICE_VERSION, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
from sqlalchemy.ext.asyncio import AsyncEngine

from verity import __version__
from verity.config import TelemetrySettings
from verity.kernel.errors import ConfigurationError


@dataclass
class Telemetry:
    provider: TracerProvider | None

    def instrument(self, app: FastAPI, engine: AsyncEngine) -> None:
        if self.provider is None:
            return
        FastAPIInstrumentor.instrument_app(
            app, tracer_provider=self.provider, excluded_urls="health/live"
        )
        SQLAlchemyInstrumentor().instrument(
            engine=engine.sync_engine, tracer_provider=self.provider
        )

    def shutdown(self) -> None:
        if self.provider is not None:
            self.provider.shutdown()


def setup_telemetry(settings: TelemetrySettings) -> Telemetry:
    if not settings.enabled:
        return Telemetry(provider=None)
    provider = TracerProvider(
        resource=Resource.create(
            {SERVICE_NAME: settings.service_name, SERVICE_VERSION: __version__}
        )
    )
    if settings.exporter == "console":
        provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
    elif settings.exporter == "otlp":
        if not settings.otlp_endpoint:
            raise ConfigurationError("telemetry.otlp_endpoint is required when exporter=otlp")
        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otlp_endpoint))
        )
    return Telemetry(provider=provider)
