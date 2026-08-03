"""A guarded client for outbound third-party APIs.

Calls to other people's servers fail in ways internal calls do not: they hang,
they rate-limit, they return 503 for ten minutes, and they do all of it while
holding one of our workers. Today `agents/base_agent.py` calls ``httpx``
directly with a fixed 60s timeout and no retry or breaker, which means a slow
provider degrades the whole app and a transient blip surfaces as a user-visible
error.

This connector supplies the three guards those calls need.

**Bounded timeouts.** Always set, never inherited from the library default.

**Retries that are safe for the method.** This is the part most retry wrappers
get wrong. Retrying a POST that already reached the server can charge a card
twice or send a message twice — the failure looks identical whether the request
was never delivered or the *response* was lost. So by default only methods that
are idempotent by definition are retried on an ambiguous failure. A POST is
retried only when the request provably never got out (a connection error), or
when the caller explicitly opts in via ``retry_unsafe_methods`` because they
know the endpoint is idempotent.

**A breaker per provider.** Once a provider is failing, stop asking. Without
this, a dead dependency turns every request into a timeout and the retries make
it worse — a retry storm aimed at something already on the floor.
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass, field

import httpx

from app.core.breaker import CircuitBreaker
from app.core.logging import get_logger

logger = get_logger(__name__)

# Status codes worth trying again: the provider is telling us it is temporarily
# unable, not that the request was wrong. 4xx other than 429 are our fault and
# retrying them just burns quota.
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})

# Methods safe to retry after an ambiguous failure, per RFC 9110 idempotency.
IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "PUT", "DELETE"})


class ConnectorError(Exception):
    """An outbound call failed after exhausting its policy."""

    def __init__(self, message: str, *, provider: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code


@dataclass(frozen=True)
class RetryPolicy:
    """How hard to try, and how long to wait between attempts."""

    max_attempts: int = 3
    backoff_base_seconds: float = 0.5
    backoff_max_seconds: float = 8.0
    #: Opt in per provider when the endpoint is known to be idempotent despite
    #: the verb — never a blanket default, see the module docstring.
    retry_unsafe_methods: bool = False
    retryable_status: frozenset[int] = field(default_factory=lambda: RETRYABLE_STATUS)

    def delay_for(self, attempt: int) -> float:
        """Exponential backoff with full jitter.

        Jitter is not decoration: without it, every caller that failed together
        retries together, and the provider gets a synchronised thundering herd
        at each backoff boundary.
        """
        ceiling = min(self.backoff_base_seconds * (2**attempt), self.backoff_max_seconds)
        return random.uniform(0, ceiling)


class Connector:
    """One configured third-party provider."""

    def __init__(
        self,
        name: str,
        base_url: str = "",
        *,
        timeout_seconds: float = 30.0,
        retry: RetryPolicy | None = None,
        headers: dict[str, str] | None = None,
        breaker_cooldown_seconds: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.retry = retry or RetryPolicy()
        self.headers = headers or {}
        self.breaker = CircuitBreaker(name, breaker_cooldown_seconds)
        # Injectable so tests do not need a live server.
        self._client = client

    async def request(self, method: str, path: str, **kwargs) -> httpx.Response:
        """Perform a guarded request, raising ``ConnectorError`` on failure."""
        if self.breaker.is_open:
            raise ConnectorError(f"{self.name} is unavailable (circuit open)", provider=self.name)

        method = method.upper()
        url = f"{self.base_url}{path}" if self.base_url else path
        headers = {**self.headers, **kwargs.pop("headers", {})}
        last_error: Exception | None = None
        last_status: int | None = None

        for attempt in range(self.retry.max_attempts):
            try:
                response = await self._send(method, url, headers=headers, **kwargs)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                # The request never reached the server, so retrying cannot
                # duplicate an effect — safe regardless of method.
                last_error = exc
            except httpx.HTTPError as exc:
                # Ambiguous: the request may have been delivered and only the
                # response lost. Retry only if the method makes that harmless.
                last_error = exc
                if not self._may_retry(method):
                    break
            else:
                if response.status_code not in self.retry.retryable_status:
                    return response
                last_status = response.status_code
                # A 429 is the provider asking us to stop, not a transport
                # failure — the method is irrelevant there, and honouring
                # Retry-After beats our own backoff curve.
                if response.status_code != 429 and not self._may_retry(method):
                    return response
                retry_after = _retry_after_seconds(response)
                if retry_after is not None and attempt < self.retry.max_attempts - 1:
                    await asyncio.sleep(retry_after)
                    continue

            if attempt < self.retry.max_attempts - 1:
                await asyncio.sleep(self.retry.delay_for(attempt))

        self.breaker.record_failure()
        logger.warning(
            "integration_call_failed",
            provider=self.name,
            method=method,
            attempts=self.retry.max_attempts,
            status=last_status,
            error=str(last_error) if last_error else None,
        )
        raise ConnectorError(
            f"{self.name} call failed after {self.retry.max_attempts} attempts",
            provider=self.name,
            status_code=last_status,
        )

    async def get(self, path: str, **kwargs) -> httpx.Response:
        return await self.request("GET", path, **kwargs)

    async def post(self, path: str, **kwargs) -> httpx.Response:
        return await self.request("POST", path, **kwargs)

    def _may_retry(self, method: str) -> bool:
        return method in IDEMPOTENT_METHODS or self.retry.retry_unsafe_methods

    async def _send(self, method: str, url: str, **kwargs) -> httpx.Response:
        if self._client is not None:
            return await self._client.request(method, url, **kwargs)
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            return await client.request(method, url, **kwargs)


def _retry_after_seconds(response: httpx.Response) -> float | None:
    """Parse ``Retry-After`` when the provider tells us how long to wait."""
    raw = response.headers.get("retry-after")
    if not raw:
        return None
    try:
        # Seconds form only; the HTTP-date form is rare and not worth the
        # parsing surface when falling back to our own backoff is correct.
        return max(0.0, float(raw))
    except ValueError:
        return None
