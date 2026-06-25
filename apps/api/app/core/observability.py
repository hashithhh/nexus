"""Observability: Prometheus metrics + OpenTelemetry tracing.

Exposes a `/metrics` endpoint and (optionally) instruments the app with OTLP
traces. Metrics are safe to use with a single-process dev server; for multi-
worker deployments set `PROMETHEUS_MULTIPROC_DIR`.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
    multiprocess,
)
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response as StarletteResponse

from app.core.config import get_settings
from app.core.logging import bind_request_context, get_logger

logger = get_logger(__name__)


def _registry() -> CollectorRegistry:
    settings = get_settings()
    if settings.prometheus_multiproc_dir:
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)  # type: ignore[no-untyped-call]
        return registry
    return CollectorRegistry()


_REGISTRY = None


def get_registry() -> CollectorRegistry:
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = _registry()
    return _REGISTRY


# --- Metrics ---------------------------------------------------------------
HTTP_REQUESTS = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["method", "path", "status"],
    registry=None,
)
HTTP_REQUEST_DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "path"],
    registry=None,
)
HTTP_IN_PROGRESS = Gauge(
    "http_requests_in_progress",
    "In-flight HTTP requests",
    registry=None,
)


def metrics_response() -> Response:
    data = generate_latest(get_registry())
    return Response(content=data, media_type=CONTENT_TYPE_LATEST)


class RequestIdMiddleware(BaseHTTPMiddleware):
    """Assigns a request id and binds it to the logging context."""

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[StarletteResponse]]
    ) -> StarletteResponse:
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        bind_request_context(request_id=request_id)
        response = await call_next(request)
        response.headers["x-request-id"] = request_id
        return response


class MetricsMiddleware(BaseHTTPMiddleware):
    """Records request count, latency, and in-flight gauge."""

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[StarletteResponse]]
    ) -> StarletteResponse:
        if request.url.path in ("/metrics", "/health", "/ready"):
            return await call_next(request)

        HTTP_IN_PROGRESS.inc()
        start = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            elapsed = time.perf_counter() - start
            HTTP_IN_PROGRESS.dec()
            path = _normalize_path(request)
            HTTP_REQUESTS.labels(method=request.method, path=path, status=str(status_code)).inc()
            HTTP_REQUEST_DURATION.labels(method=request.method, path=path).observe(elapsed)
            logger.info(
                "request_completed",
                method=request.method,
                path=path,
                status=status_code,
                duration_ms=round(elapsed * 1000, 2),
            )


def _normalize_path(request: Request) -> str:
    # Use the route template if matched (avoids label cardinality explosion).
    route = request.scope.get("route")
    if route is not None and getattr(route, "path", None):
        return str(route.path)
    return request.url.path


def configure_otel(app: FastAPI) -> None:
    """Optionally enable OpenTelemetry OTLP tracing."""
    settings = get_settings()
    if not settings.enable_otel:
        return
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        resource = Resource.create({"service.name": settings.otel_service_name})
        provider = TracerProvider(resource=resource)
        provider.add_span_processor(
            BatchSpanProcessor(
                OTLPSpanExporter(
                    endpoint=settings.otel_exporter_otlp_endpoint,
                    insecure=True,
                )
            )
        )
        trace.set_tracer_provider(provider)
        FastAPIInstrumentor.instrument_app(app)
    except Exception as e:
        logger.warning("otel_init_failed", error=str(e))
