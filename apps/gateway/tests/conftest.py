"""Fake OpenAI-compatible backends behind one httpx.MockTransport.

Each backend is addressed by host (http://a, http://b, ...). A test sets how a
host answers chat requests and probes; the gateway talks to them exactly as it
would to Ollama or llama.cpp over the network.
"""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest

from gateway.app import create_app
from gateway.config import BackendConfig, Settings
from gateway.router import Router

Chat = Callable[[httpx.Request], Awaitable[httpx.Response]]


def chunk(text: str | None = None, finish: str | None = None) -> dict[str, Any]:
    delta: dict[str, Any] = {} if text is None else {"content": text}
    return {
        "id": "chatcmpl-fake",
        "object": "chat.completion.chunk",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }


def stream(
    tokens: list[str],
    *,
    delay: float = 0.0,
    gate: asyncio.Event | None = None,
    fail_after: int | None = None,
    usage: bool = True,
) -> Chat:
    async def respond(request: httpx.Request) -> httpx.Response:
        async def body() -> AsyncIterator[bytes]:
            if gate is not None:
                await gate.wait()
            role = {"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}
            yield f"data: {json.dumps({**chunk(), 'choices': [role]})}\n\n".encode()
            for index, token in enumerate(tokens):
                if fail_after is not None and index == fail_after:
                    raise httpx.ReadError("connection reset")
                if delay:
                    await asyncio.sleep(delay)
                yield f"data: {json.dumps(chunk(token))}\n\n".encode()
            yield f"data: {json.dumps(chunk(finish='stop'))}\n\n".encode()
            if usage:
                totals = {"prompt_tokens": 7, "completion_tokens": len(tokens)}
                yield f"data: {json.dumps({'choices': [], 'usage': totals})}\n\n".encode()
            yield b"data: [DONE]\n\n"

        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body())

    return respond


def status(code: int) -> Chat:
    async def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(code, json={"error": "nope"})

    return respond


def refuse() -> Chat:
    async def respond(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    return respond


class Fakes:
    def __init__(self) -> None:
        self.chat: dict[str, Chat] = {}
        self.up: dict[str, bool] = defaultdict(lambda: True)
        self.calls: dict[str, int] = defaultdict(int)
        self.bodies: dict[str, list[dict[str, Any]]] = defaultdict(list)

    async def handle(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if request.url.path in ("/health", "/api/tags", "/v1/models"):
            return httpx.Response(200 if self.up[host] else 503)
        self.calls[host] += 1
        self.bodies[host].append(json.loads(request.content))
        return await self.chat[host](request)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)


def backend(name: str, **overrides: Any) -> BackendConfig:
    values: dict[str, Any] = {
        "name": name,
        "kind": "llamacpp",
        "url": f"http://{name}",
        "model": f"{name}-model",
        "aliases": ["default"],
        "max_concurrency": 1,
        "max_queue": 4,
        "priority": ord(name),
    }
    values.update(overrides)
    return BackendConfig(**values)


@pytest.fixture
def fakes() -> Fakes:
    return Fakes()


@pytest.fixture
def gateway(fakes: Fakes) -> Callable[..., Any]:
    @asynccontextmanager
    async def start(
        backends: list[BackendConfig], **settings: Any
    ) -> AsyncIterator[tuple[httpx.AsyncClient, Router]]:
        values: dict[str, Any] = {
            "backends": backends,
            "health_interval_seconds": 3600,
            "queue_timeout_seconds": 5,
            "first_token_timeout_seconds": 5,
        }
        values.update(settings)
        app = create_app(Settings(**values), transport=fakes.transport())
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://gw") as client:
                yield client, app.state.router

    return start


def ask(model: str = "default", **extra: Any) -> dict[str, Any]:
    return {"model": model, "messages": [{"role": "user", "content": "hi"}], **extra}


async def wait_for(predicate: Callable[[], bool], timeout: float = 2.0) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.005)
