"""HTTP surface: an OpenAI-compatible chat endpoint plus health, status and metrics.

    POST /v1/chat/completions   stream or single reply, OpenAI wire format
    GET  /v1/models             every model name and alias a backend serves
    GET  /healthz               process is up
    GET  /readyz                at least one backend is in rotation
    GET  /status                per-backend health, queue and in-flight counts
    GET  /metrics               Prometheus

Responses carry x-gateway-backend and x-gateway-queue-ms; single replies also
carry x-gateway-ttft-ms and x-gateway-tokens-per-second.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from gateway.config import Settings, get_settings
from gateway.router import GatewayError, Item, Router, Start, Stats
from gateway.upstream import UpstreamError, chunk_text

logger = logging.getLogger("gateway")


def _error(status: int, code: str, message: str, headers: dict[str, str] | None = None) -> Response:
    return JSONResponse(
        {"error": {"type": code, "message": message}}, status_code=status, headers=headers
    )


async def _health_loop(router: Router, interval: float) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            await router.check_health()
        except Exception:
            logger.exception("health check round failed")


def create_app(
    settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        resolved = settings or get_settings()
        client = httpx.AsyncClient(
            transport=transport, limits=httpx.Limits(max_connections=200), trust_env=False
        )
        router = Router(resolved, client)
        app.state.settings = resolved
        app.state.router = router
        await router.check_health()
        task = asyncio.create_task(_health_loop(router, resolved.health_interval_seconds))
        logger.info("gateway ready with %d backend(s)", len(router.backends))
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            await client.aclose()

    app = FastAPI(title="Nexus model gateway", version="0.1.0", lifespan=lifespan)

    def authorized(request: Request) -> bool:
        expected: str = request.app.state.settings.api_key
        if not expected:
            return True
        supplied = request.headers.get("authorization", "")
        return secrets.compare_digest(supplied, f"Bearer {expected}")

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz(request: Request) -> Response:
        router: Router = request.app.state.router
        if router.ready():
            return JSONResponse({"status": "ready"})
        return JSONResponse({"status": "no healthy backend"}, status_code=503)

    @app.get("/status")
    async def status(request: Request) -> Response:
        if not authorized(request):
            return _error(401, "unauthorized", "Missing or invalid bearer token.")
        router: Router = request.app.state.router
        return JSONResponse({"backends": [b.status() for b in router.backends]})

    @app.get("/metrics")
    async def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/v1/models")
    async def models(request: Request) -> Response:
        if not authorized(request):
            return _error(401, "unauthorized", "Missing or invalid bearer token.")
        router: Router = request.app.state.router
        return JSONResponse(
            {
                "object": "list",
                "data": [
                    {"id": name, "object": "model", "owned_by": "nexus-gateway"}
                    for name in router.models()
                ],
            }
        )

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request) -> Response:
        if not authorized(request):
            return _error(401, "unauthorized", "Missing or invalid bearer token.")
        try:
            body = await request.json()
        except ValueError:
            return _error(400, "invalid_request", "Body must be JSON.")
        if not isinstance(body, dict):
            return _error(400, "invalid_request", "Body must be a JSON object.")
        model = body.get("model")
        messages = body.get("messages")
        if not isinstance(model, str) or not model:
            return _error(400, "invalid_request", "'model' is required.")
        if not isinstance(messages, list) or not messages:
            return _error(400, "invalid_request", "'messages' must be a non-empty list.")

        wants_stream = bool(body.get("stream"))
        options = body.get("stream_options")
        wants_usage = isinstance(options, dict) and bool(options.get("include_usage"))
        upstream_body = {k: v for k, v in body.items() if k not in ("stream", "stream_options")}

        router: Router = request.app.state.router
        items = router.complete(upstream_body, model)
        try:
            first = await anext(items)
        except GatewayError as exc:
            await items.aclose()
            headers = {"Retry-After": "1"} if exc.status == 429 else None
            return _error(exc.status, exc.code, exc.message, headers)
        except BaseException:
            await items.aclose()
            raise
        assert isinstance(first, Start)
        headers = {
            "x-gateway-backend": first.backend,
            "x-gateway-queue-ms": str(round(first.queue_wait * 1000)),
        }

        if wants_stream:
            return StreamingResponse(
                _sse(items, wants_usage),
                media_type="text/event-stream",
                headers={**headers, "Cache-Control": "no-cache"},
            )
        try:
            return await _single_reply(items, model, headers)
        finally:
            await items.aclose()

    return app


async def _sse(items: AsyncGenerator[Item, None], wants_usage: bool) -> AsyncIterator[bytes]:
    try:
        async for item in items:
            if isinstance(item, Stats | Start):
                continue
            if not item.get("choices") and not wants_usage:
                continue
            yield f"data: {json.dumps(item)}\n\n".encode()
        yield b"data: [DONE]\n\n"
    except UpstreamError as exc:
        # Headers are long gone; an in-band error is the only signal left.
        error = {"error": {"type": "upstream_failed", "message": str(exc)}}
        yield f"data: {json.dumps(error)}\n\n".encode()
    finally:
        await items.aclose()


async def _single_reply(
    items: AsyncGenerator[Item, None], model: str, headers: dict[str, str]
) -> Response:
    parts: list[str] = []
    completion_id = f"chatcmpl-{uuid.uuid4().hex}"
    stats: Stats | None = None
    try:
        async for item in items:
            if isinstance(item, Stats):
                stats = item
            elif isinstance(item, dict):
                parts.append(chunk_text(item))
                if isinstance(item.get("id"), str):
                    completion_id = item["id"]
    except UpstreamError as exc:
        return _error(502, "upstream_failed", str(exc), headers)

    usage: dict[str, Any] = {}
    if stats is not None:
        completion = stats.completion_tokens
        prompt = stats.prompt_tokens
        usage = {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": (prompt or 0) + completion,
        }
        if stats.time_to_first_token is not None:
            headers["x-gateway-ttft-ms"] = str(round(stats.time_to_first_token * 1000))
        if stats.tokens_per_second is not None:
            headers["x-gateway-tokens-per-second"] = f"{stats.tokens_per_second:.2f}"
    return JSONResponse(
        {
            "id": completion_id,
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "".join(parts)},
                    "finish_reason": stats.finish_reason if stats is not None else None,
                }
            ],
            "usage": usage,
        },
        headers=headers,
    )


app = create_app()
