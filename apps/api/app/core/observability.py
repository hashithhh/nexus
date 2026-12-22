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
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import get_settings
from app.core.logging import bind_request_context, get_logger

logger = get_logger(__name__)


def _registry() -> CollectorRegistry:
    settings = get_settings()
    if settings.prometheus_multiproc_dir:
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)  # type: ignore[no-untyped-call]
        return registry
    return METRICS


_REGISTRY = None


def get_registry() -> CollectorRegistry:
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = _registry()
    return _REGISTRY


# Multiprocess collectors are registered only on the scrape side.
METRICS = CollectorRegistry()
EMBEDDING_LOOKUPS = Counter(
    "nexus_embeddings_total", "Embedding resolution", ["purpose", "source"], registry=METRICS
)
JOB_EVENTS = Counter(
    "nexus_jobs_total", "Durable job transitions", ["kind", "event"], registry=METRICS
)
JOB_SECONDS = Histogram("nexus_job_seconds", "Work duration", ["kind"], registry=METRICS)
PROVIDER_EVENTS = Counter(
    "nexus_model_calls_total", "Model calls", ["provider", "outcome"], registry=METRICS
)
TOKEN_USAGE = Counter(
    "nexus_tokens_total", "Provider reported tokens", ["provider", "direction"], registry=METRICS
)

HTTP_REQUESTS = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["method", "path", "status"],
    registry=METRICS,
)
HTTP_REQUEST_DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "path"],
    registry=METRICS,
)
HTTP_IN_PROGRESS = Gauge(
    "http_requests_in_progress",
    "In-flight HTTP requests",
    registry=METRICS,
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


class MetricsMiddleware:
    """Measure the complete ASGI response including streamed chunks."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in ("/metrics", "/health", "/ready"):
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        status_code = 500

        async def capture(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
            await send(message)

        HTTP_IN_PROGRESS.inc()
        start = time.perf_counter()
        try:
            await self.app(scope, receive, capture)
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
    return "__unmatched__"


class TraceMiddleware:
    """Name spans after routing. Preflight requests may never match a route.

    No raw URLs, query tokens, prompts or response bodies enter span attributes.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in ("/health", "/ready", "/metrics"):
            await self.app(scope, receive, send)
            return
        from opentelemetry import trace
        from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

        request = Request(scope)
        context = TraceContextTextMapPropagator().extract(dict(request.headers))
        with trace.get_tracer(__name__).start_as_current_span(
            request.method,
            context=context,
            kind=trace.SpanKind.SERVER,
            attributes={"http.request.method": request.method},
            record_exception=False,
            set_status_on_exception=False,
        ) as span:

            async def capture(message: Message) -> None:
                if message["type"] == "http.response.start":
                    span.set_attribute("http.response.status_code", message["status"])
                    if message["status"] >= 500:
                        span.set_status(trace.StatusCode.ERROR)
                await send(message)

            try:
                await self.app(scope, receive, capture)
            except Exception:
                span.set_status(trace.StatusCode.ERROR)
                raise
            finally:
                route = _normalize_path(request)
                span.set_attribute("http.route", route)
                span.update_name(f"{request.method} {route}")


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
        app.add_middleware(TraceMiddleware)
    except Exception as e:
        logger.warning("otel_init_failed", error=str(e))
