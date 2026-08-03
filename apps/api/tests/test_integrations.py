"""Phase 7 — outbound integrations layer.

The load-bearing test is `test_a_post_is_not_retried_after_an_ambiguous_failure`.
Every other guard here is a performance or availability concern; that one is a
correctness concern. When a POST fails after the request left the machine, the
transport cannot tell "never delivered" from "delivered, response lost" — and
retrying the second case sends the side effect twice. A retry wrapper that gets
this wrong will double-charge somebody.
"""

from __future__ import annotations

import httpx
import pytest

from app.integrations.connector import Connector, ConnectorError, RetryPolicy

FAST = RetryPolicy(max_attempts=3, backoff_base_seconds=0.0, backoff_max_seconds=0.0)


class ScriptedClient:
    """Replays a list of responses/exceptions, recording every attempt."""

    def __init__(self, script: list) -> None:
        self.script = list(script)
        self.calls: list[tuple[str, str]] = []

    async def request(self, method: str, url: str, **_kwargs) -> httpx.Response:
        self.calls.append((method, url))
        item = self.script.pop(0) if self.script else httpx.Response(200)
        if isinstance(item, Exception):
            raise item
        return item


def _connector(script: list, **kwargs) -> tuple[Connector, ScriptedClient]:
    client = ScriptedClient(script)
    connector = Connector(
        "acme",
        "https://api.example.com",
        retry=kwargs.pop("retry", FAST),
        client=client,  # type: ignore[arg-type]
        **kwargs,
    )
    return connector, client


@pytest.mark.asyncio
async def test_a_successful_call_is_not_retried() -> None:
    connector, client = _connector([httpx.Response(200, json={"ok": True})])

    response = await connector.get("/thing")

    assert response.status_code == 200
    assert len(client.calls) == 1


@pytest.mark.asyncio
async def test_a_transient_failure_is_retried_then_succeeds() -> None:
    connector, client = _connector([httpx.Response(503), httpx.Response(200)])

    response = await connector.get("/thing")

    assert response.status_code == 200
    assert len(client.calls) == 2


@pytest.mark.asyncio
async def test_a_client_error_is_returned_not_retried() -> None:
    """A 404 is our mistake. Retrying it just burns quota."""
    connector, client = _connector([httpx.Response(404)])

    response = await connector.get("/missing")

    assert response.status_code == 404
    assert len(client.calls) == 1


@pytest.mark.asyncio
async def test_a_post_is_not_retried_after_an_ambiguous_failure() -> None:
    """The correctness case.

    A ReadTimeout means the request left the machine. Whether the server
    applied it is unknowable, so a retry risks performing the side effect
    twice. Non-idempotent methods must fail instead.
    """
    connector, client = _connector([httpx.ReadTimeout("timed out"), httpx.Response(200)])

    with pytest.raises(ConnectorError):
        await connector.post("/charge")

    assert len(client.calls) == 1, "a possibly-delivered POST must not be repeated"


@pytest.mark.asyncio
async def test_a_post_is_retried_when_it_provably_never_left() -> None:
    """A connection error means nothing reached the server, so it is safe."""
    connector, client = _connector([httpx.ConnectError("refused"), httpx.Response(200)])

    response = await connector.post("/charge")

    assert response.status_code == 200
    assert len(client.calls) == 2


@pytest.mark.asyncio
async def test_unsafe_retries_can_be_opted_into() -> None:
    """Some endpoints are idempotent despite the verb — the caller must say so."""
    connector, client = _connector(
        [httpx.ReadTimeout("timed out"), httpx.Response(200)],
        retry=RetryPolicy(
            max_attempts=3,
            backoff_base_seconds=0.0,
            backoff_max_seconds=0.0,
            retry_unsafe_methods=True,
        ),
    )

    response = await connector.post("/idempotent-thing")

    assert response.status_code == 200
    assert len(client.calls) == 2


@pytest.mark.asyncio
async def test_exhausting_attempts_raises_with_the_last_status() -> None:
    connector, client = _connector([httpx.Response(503)] * 3)

    with pytest.raises(ConnectorError) as excinfo:
        await connector.get("/flaky")

    assert excinfo.value.provider == "acme"
    assert excinfo.value.status_code == 503
    assert len(client.calls) == 3


@pytest.mark.asyncio
async def test_a_failing_provider_trips_the_breaker() -> None:
    """Stop asking a provider that is already on the floor."""
    connector, client = _connector([httpx.Response(503)] * 3)

    with pytest.raises(ConnectorError):
        await connector.get("/flaky")
    attempts_before = len(client.calls)

    with pytest.raises(ConnectorError, match="circuit open"):
        await connector.get("/flaky")

    assert len(client.calls) == attempts_before, "no further calls while open"


@pytest.mark.asyncio
async def test_the_breaker_is_per_provider() -> None:
    """One dead provider must not disable a healthy, unrelated one."""
    broken, _ = _connector([httpx.Response(503)] * 3)
    healthy, healthy_client = _connector([httpx.Response(200)])

    with pytest.raises(ConnectorError):
        await broken.get("/flaky")

    assert (await healthy.get("/fine")).status_code == 200
    assert len(healthy_client.calls) == 1


@pytest.mark.asyncio
async def test_retry_after_is_honoured_over_our_own_backoff(monkeypatch) -> None:
    """When a provider says how long to wait, that beats guessing."""
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr("app.integrations.connector.asyncio.sleep", fake_sleep)
    connector, _ = _connector(
        [httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200)]
    )

    response = await connector.get("/limited")

    assert response.status_code == 200
    assert slept == [7.0]


@pytest.mark.asyncio
async def test_a_429_is_retried_even_for_a_post() -> None:
    """A 429 means the request was refused, not applied — no side effect to
    duplicate, so method safety is not the constraint here."""
    connector, client = _connector(
        [httpx.Response(429, headers={"Retry-After": "0"}), httpx.Response(200)]
    )

    response = await connector.post("/limited")

    assert response.status_code == 200
    assert len(client.calls) == 2


def test_backoff_is_bounded_and_jittered() -> None:
    policy = RetryPolicy(backoff_base_seconds=1.0, backoff_max_seconds=4.0)

    delays = [policy.delay_for(attempt) for attempt in range(6) for _ in range(20)]

    assert all(0.0 <= d <= 4.0 for d in delays), "must never exceed the ceiling"
    assert len(set(delays)) > 1, "identical delays would synchronise every caller"
