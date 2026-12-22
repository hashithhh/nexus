"""Backend selection, admission, fallback and per-request measurement.

A request goes to the healthy backend that serves its model with the lowest
expected wait (or strictly by priority, see config.Routing).
It moves to the next candidate when the queue is full or times out, or when
the backend fails before producing a token. Once a token has been sent on,
the request is committed to that backend: a failure after that point ends the
response rather than restarting it elsewhere, so a caller never receives two
different beginnings.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import dataclass, field
from typing import Any

import httpx

from gateway.admission import Admission, QueueFull, QueueTimeout
from gateway.config import HEALTH_PATHS, BackendConfig, Settings
from gateway.metrics import (
    BACKEND_HEALTHY,
    COMPLETION_TOKENS,
    FALLBACKS,
    IN_FLIGHT,
    QUEUE_DEPTH,
    QUEUE_WAIT,
    REJECTED,
    REQUESTS,
    TOKENS_PER_SECOND,
    TTFT,
)
from gateway.upstream import UpstreamError, chunk_finish_reason, chunk_text, stream_chat


class GatewayError(Exception):
    status = 503
    code = "unavailable"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class UnknownModel(GatewayError):
    status = 404
    code = "model_not_found"


class Busy(GatewayError):
    """Every candidate's queue is full: the caller should retry shortly."""

    status = 429
    code = "busy"


class Unavailable(GatewayError):
    status = 503
    code = "unavailable"


class Rejected(GatewayError):
    """The backend refused the request itself (4xx); retrying elsewhere won't help."""

    code = "upstream_rejected"

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class Start:
    """Yielded once, just before the first chunk: the request is committed."""

    backend: str
    queue_wait: float


@dataclass
class Stats:
    """Yielded last, after the final chunk."""

    backend: str
    queue_wait: float
    time_to_first_token: float | None
    completion_tokens: int
    prompt_tokens: int | None
    tokens_per_second: float | None
    finish_reason: str | None


Item = Start | Stats | dict[str, Any]

_EWMA_WEIGHT = 0.3


class _BeforeFirstToken(Exception):
    def __init__(self, error: UpstreamError) -> None:
        super().__init__(str(error))
        self.error = error


@dataclass
class Backend:
    config: BackendConfig
    unhealthy_after: int
    admission: Admission = field(init=False)
    healthy: bool = True
    consecutive_failures: int = 0
    last_error: str | None = None
    # Exponentially weighted mean of admitted-to-finished seconds; None until
    # the first success, which makes an unmeasured backend look as fast as
    # the fastest measured one so it gets tried.
    mean_request_seconds: float | None = None

    def observe_duration(self, seconds: float) -> None:
        if self.mean_request_seconds is None:
            self.mean_request_seconds = seconds
        else:
            self.mean_request_seconds += _EWMA_WEIGHT * (seconds - self.mean_request_seconds)

    def __post_init__(self) -> None:
        self.admission = Admission(self.config.max_concurrency, self.config.max_queue)

    @property
    def name(self) -> str:
        return self.config.name

    def record_success(self) -> None:
        self.consecutive_failures = 0
        self.healthy = True
        self.last_error = None

    def record_failure(self, reason: str) -> None:
        self.consecutive_failures += 1
        self.last_error = reason
        if self.consecutive_failures >= self.unhealthy_after:
            self.healthy = False

    def status(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.config.kind,
            "model": self.config.model,
            "aliases": self.config.aliases,
            "priority": self.config.priority,
            "healthy": self.healthy,
            "consecutive_failures": self.consecutive_failures,
            "last_error": self.last_error,
            "in_flight": self.admission.in_flight,
            "queued": self.admission.waiting,
            "max_concurrency": self.config.max_concurrency,
            "max_queue": self.config.max_queue,
            "mean_request_seconds": self.mean_request_seconds,
        }


class Router:
    def __init__(self, settings: Settings, client: httpx.AsyncClient) -> None:
        self.settings = settings
        self.client = client
        self.backends = [Backend(c, settings.unhealthy_after) for c in settings.backends]
        for backend in self.backends:
            # Read at scrape time, so the gauges can never drift from the truth.
            self._export(backend)

    @staticmethod
    def _export(backend: Backend) -> None:
        admission = backend.admission

        def queued() -> float:
            return float(admission.waiting)

        def in_flight() -> float:
            return float(admission.in_flight)

        def healthy() -> float:
            return 1.0 if backend.healthy else 0.0

        QUEUE_DEPTH.labels(backend.name).set_function(queued)
        IN_FLIGHT.labels(backend.name).set_function(in_flight)
        BACKEND_HEALTHY.labels(backend.name).set_function(healthy)

    def models(self) -> list[str]:
        names: dict[str, None] = {}
        for backend in self.backends:
            names[backend.config.model] = None
            for alias in backend.config.aliases:
                names[alias] = None
        return list(names)

    def ready(self) -> bool:
        return any(b.healthy for b in self.backends)

    async def check_health(self) -> None:
        await asyncio.gather(*(self._probe(b) for b in self.backends))

    async def _probe(self, backend: Backend) -> None:
        url = backend.config.url.rstrip("/") + HEALTH_PATHS[backend.config.kind]
        headers = (
            {"Authorization": f"Bearer {backend.config.api_key}"} if backend.config.api_key else {}
        )
        try:
            response = await self.client.get(
                url, headers=headers, timeout=self.settings.health_timeout_seconds
            )
        except httpx.HTTPError as exc:
            backend.record_failure(f"probe failed: {type(exc).__name__}")
            return
        if response.status_code == 200:
            backend.record_success()
        else:
            backend.record_failure(f"probe returned {response.status_code}")

    async def complete(self, body: dict[str, Any], model: str) -> AsyncGenerator[Item, None]:
        serving = [b for b in self.backends if b.config.serves(model)]
        if not serving:
            REJECTED.labels("unknown_model").inc()
            raise UnknownModel(f"No backend serves model '{model}'.")
        candidates = self._order([b for b in serving if b.healthy])
        if not candidates:
            REJECTED.labels("no_healthy_backend").inc()
            raise Unavailable(f"No healthy backend serves model '{model}'.")

        queues_full = False
        last_failure: str | None = None
        for backend in candidates:
            try:
                async with backend.admission.slot(self.settings.queue_timeout_seconds) as waited:
                    QUEUE_WAIT.labels(backend.name).observe(waited)
                    async with aclosing(self._generate(backend, body, waited)) as items:
                        async for item in items:
                            yield item
                    return
            except QueueFull:
                queues_full = True
                FALLBACKS.labels(backend.name, "queue_full").inc()
            except QueueTimeout:
                last_failure = f"{backend.name}: timed out waiting for a slot"
                FALLBACKS.labels(backend.name, "queue_timeout").inc()
            except _BeforeFirstToken as exc:
                error = exc.error
                if not error.retryable:
                    REQUESTS.labels(backend.name, "rejected").inc()
                    raise Rejected(str(error), error.status) from error
                backend.record_failure(str(error))
                last_failure = str(error)
                REQUESTS.labels(backend.name, "fallback").inc()
                FALLBACKS.labels(backend.name, "upstream_error").inc()

        if last_failure is None and queues_full:
            REJECTED.labels("queues_full").inc()
            raise Busy("All backends are at capacity. Retry shortly.")
        REJECTED.labels("all_backends_failed").inc()
        raise Unavailable(last_failure or "No backend could serve the request.")

    def _order(self, backends: list[Backend]) -> list[Backend]:
        if self.settings.routing == "priority":
            return sorted(backends, key=lambda b: b.config.priority)
        measured = [b.mean_request_seconds for b in backends if b.mean_request_seconds]
        default = min(measured) if measured else 1.0

        def expected_wait(b: Backend) -> tuple[float, int]:
            seconds = b.mean_request_seconds or default
            return (b.admission.load() + 1 / b.config.max_concurrency) * seconds, b.config.priority

        return sorted(backends, key=expected_wait)

    async def _generate(
        self, backend: Backend, body: dict[str, Any], waited: float
    ) -> AsyncGenerator[Item, None]:
        started = time.monotonic()
        stream = stream_chat(self.client, backend.config, body)
        held: list[dict[str, Any]] = []
        first_token_at: float | None = None
        tokens = 0
        usage: dict[str, Any] = {}
        finish_reason: str | None = None

        def observe(chunk: dict[str, Any]) -> None:
            nonlocal first_token_at, tokens, finish_reason
            if chunk_text(chunk):
                tokens += 1
                if first_token_at is None:
                    first_token_at = time.monotonic()
            if (reason := chunk_finish_reason(chunk)) is not None:
                finish_reason = reason
            if isinstance(chunk.get("usage"), dict):
                usage.update(chunk["usage"])

        committed = False
        try:
            # Phase 1: nothing has reached the caller, so any failure here can
            # still fall back. Hold chunks until the first token arrives.
            try:
                async with asyncio.timeout(self.settings.first_token_timeout_seconds):
                    async for chunk in stream:
                        observe(chunk)
                        held.append(chunk)
                        if first_token_at is not None:
                            break
            except TimeoutError:
                raise _BeforeFirstToken(
                    UpstreamError(f"{backend.name}: no token within the deadline", status=504)
                ) from None
            except UpstreamError as exc:
                raise _BeforeFirstToken(exc) from exc

            # Phase 2: committed to this backend.
            committed = True
            yield Start(backend.name, waited)
            for chunk in held:
                yield chunk
            async for chunk in stream:
                observe(chunk)
                yield chunk
        except UpstreamError as exc:
            backend.record_failure(str(exc))
            REQUESTS.labels(backend.name, "failed_mid_stream").inc()
            raise
        except (GeneratorExit, asyncio.CancelledError):
            if committed:
                REQUESTS.labels(backend.name, "cancelled").inc()
            raise
        finally:
            await stream.aclose()

        finished = time.monotonic()
        backend.record_success()
        backend.observe_duration(finished - started)
        reported = usage.get("completion_tokens")
        completion_tokens = reported if isinstance(reported, int) else tokens
        ttft = first_token_at - started if first_token_at is not None else None
        rate: float | None = None
        if first_token_at is not None and completion_tokens > 1 and finished > first_token_at:
            rate = (completion_tokens - 1) / (finished - first_token_at)
        if ttft is not None:
            TTFT.labels(backend.name).observe(ttft)
        if rate is not None:
            TOKENS_PER_SECOND.labels(backend.name).observe(rate)
        COMPLETION_TOKENS.labels(backend.name).inc(completion_tokens)
        REQUESTS.labels(backend.name, "success").inc()
        prompt = usage.get("prompt_tokens")
        yield Stats(
            backend=backend.name,
            queue_wait=waited,
            time_to_first_token=ttft,
            completion_tokens=completion_tokens,
            prompt_tokens=prompt if isinstance(prompt, int) else None,
            tokens_per_second=rate,
            finish_reason=finish_reason,
        )
