from __future__ import annotations

import json
import logging
from datetime import UTC, datetime

from app.core.config import Settings

logger = logging.getLogger("planproof")


class JsonLogFormatter(logging.Formatter):
    """One JSON object per line. The message is the formatted log text, never a secret field."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def build_log_formatter(log_format: str) -> logging.Formatter:
    if log_format == "json":
        return JsonLogFormatter()
    return logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")


def configure_logging(settings: Settings) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(build_log_formatter(settings.planproof_log_format))
    logger.setLevel(logging.INFO)
    logger.handlers = [handler]
    logger.propagate = False


def configure_observability(settings: Settings, app) -> None:
    """Enable OTel when configured, while keeping local/test runs dependency-light."""
    if not settings.otel_exporter_otlp_endpoint:
        return
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:
        logger.warning("otel_unavailable", extra={"service": settings.otel_service_name})
        return
    provider = TracerProvider(Resource.create({"service.name": settings.otel_service_name}))
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=str(settings.otel_exporter_otlp_endpoint)))
    )
    trace.set_tracer_provider(provider)
    FastAPIInstrumentor.instrument_app(app)
