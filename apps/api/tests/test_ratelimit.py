"""Phase 7 — request rate limiting.

Two assertions carry the most weight here, and neither is "it returns 429":

* `test_limiter_fails_open_when_redis_is_down` — a limiter that hard-fails on a
  Redis blip has made availability worse than having no limiter at all.
* `test_two_users_do_not_share_a_budget` — if identity fell back to IP for
  authenticated callers, everyone behind one NAT would share a bucket and the
  limit would be unusable in exactly the deployments that need it.
"""

from __future__ import annotations

import time

import pytest

from app.core import ratelimit
from app.core.config import reset_settings_cache
from app.core.ratelimit import check_limit


class FakePipeline:
    def __init__(self, store: FakeRedis) -> None:
        self.store = store
        self.ops: list[tuple[str, str]] = []

    def incr(self, key: str) -> None:
        self.ops.append(("incr", key))

    def expire(self, key: str, _seconds: int) -> None:
        self.ops.append(("expire", key))

    async def execute(self) -> list[int]:
        results = []
        for op, key in self.ops:
            if op == "incr":
                self.store.counts[key] = self.store.counts.get(key, 0) + 1
                results.append(self.store.counts[key])
            else:
                results.append(1)
        return results


class FakeRedis:
    """Minimal INCR/EXPIRE store — enough for a fixed-window counter."""

    def __init__(self, *, explode: bool = False) -> None:
        self.counts: dict[str, int] = {}
        self.explode = explode

    def pipeline(self) -> FakePipeline:
        if self.explode:
            raise ConnectionError("redis is down")
        return FakePipeline(self)


@pytest.fixture
def fake_redis(monkeypatch):
    # Close the breaker first: a previous test that exercised the failure path
    # would otherwise leave it open and silently allow everything here.
    ratelimit.reset_breaker()
    store = FakeRedis()
    monkeypatch.setattr(ratelimit, "get_redis", lambda: store)
    return store


@pytest.mark.asyncio
async def test_requests_under_the_limit_are_allowed(fake_redis) -> None:
    verdicts = [await check_limit("user:a", limit=3) for _ in range(3)]

    assert all(v.allowed for v in verdicts)
    assert [v.remaining for v in verdicts] == [2, 1, 0]


@pytest.mark.asyncio
async def test_the_request_past_the_limit_is_refused(fake_redis) -> None:
    for _ in range(3):
        await check_limit("user:b", limit=3)

    verdict = await check_limit("user:b", limit=3)

    assert verdict.allowed is False
    assert verdict.remaining == 0
    assert 0 < verdict.retry_after <= 60, "clients need a usable backoff hint"


@pytest.mark.asyncio
async def test_two_users_do_not_share_a_budget(fake_redis) -> None:
    """Identity is per user, so one caller cannot exhaust another's quota."""
    for _ in range(3):
        await check_limit("user:noisy", limit=3)

    assert (await check_limit("user:noisy", limit=3)).allowed is False
    assert (await check_limit("user:quiet", limit=3)).allowed is True


@pytest.mark.asyncio
async def test_the_window_rolls_over(fake_redis, monkeypatch) -> None:
    """A new window is a fresh budget, not a permanent ban."""
    now = time.time()
    monkeypatch.setattr(ratelimit.time, "time", lambda: now)
    for _ in range(2):
        await check_limit("user:c", limit=2)
    assert (await check_limit("user:c", limit=2)).allowed is False

    # Same identity, next minute.
    monkeypatch.setattr(ratelimit.time, "time", lambda: now + 61)
    assert (await check_limit("user:c", limit=2)).allowed is True


@pytest.mark.asyncio
async def test_limiter_fails_open_when_redis_is_down(monkeypatch) -> None:
    """Availability beats enforcement. A dead Redis must not 429 everyone."""
    ratelimit.reset_breaker()
    monkeypatch.setattr(ratelimit, "get_redis", lambda: FakeRedis(explode=True))

    verdict = await check_limit("user:d", limit=1)

    assert verdict.allowed is True
    assert verdict.remaining == verdict.limit


@pytest.mark.asyncio
async def test_a_dead_redis_is_not_retried_on_every_request(monkeypatch) -> None:
    """Failing open is not enough on its own.

    Without a breaker, every request still pays a connection timeout while
    Redis is down — turning an outage in a non-critical dependency into
    latency on the whole API.
    """
    ratelimit.reset_breaker()
    dead = FakeRedis(explode=True)
    attempts = 0

    def counting_get_redis():
        nonlocal attempts
        attempts += 1
        return dead

    monkeypatch.setattr(ratelimit, "get_redis", counting_get_redis)

    for _ in range(5):
        assert (await check_limit("user:breaker", limit=1)).allowed is True

    assert attempts == 1, "Redis must be tried once, then skipped for the cooldown"

    ratelimit.reset_breaker()


@pytest.mark.asyncio
async def test_a_non_positive_limit_disables_the_bucket(fake_redis) -> None:
    assert (await check_limit("user:e", limit=0)).allowed is True


# ------------------------------------------------------------------ routes


@pytest.mark.asyncio
async def test_auth_route_returns_429_with_retry_after(client, fake_redis, monkeypatch) -> None:
    """The limit has to be reachable through a real route, headers and all."""
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_AUTH_PER_MINUTE", "2")
    reset_settings_cache()
    try:
        payload = {"email": "rl@example.com", "password": "SuperSecret-123"}
        # Two allowed (they 401 on unknown credentials, but still count).
        await client.post("/api/v1/auth/login", json=payload)
        await client.post("/api/v1/auth/login", json=payload)

        blocked = await client.post("/api/v1/auth/login", json=payload)

        assert blocked.status_code == 429
        assert blocked.json()["error"]["code"] == "rate_limited"
        assert "Retry-After" in blocked.headers
    finally:
        monkeypatch.delenv("RATE_LIMIT_ENABLED", raising=False)
        monkeypatch.delenv("RATE_LIMIT_AUTH_PER_MINUTE", raising=False)
        reset_settings_cache()


@pytest.mark.asyncio
async def test_rate_limiting_can_be_switched_off(client, fake_redis, monkeypatch) -> None:
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "false")
    monkeypatch.setenv("RATE_LIMIT_AUTH_PER_MINUTE", "1")
    reset_settings_cache()
    try:
        payload = {"email": "off@example.com", "password": "SuperSecret-123"}
        for _ in range(4):
            response = await client.post("/api/v1/auth/login", json=payload)
            assert response.status_code != 429
    finally:
        monkeypatch.delenv("RATE_LIMIT_ENABLED", raising=False)
        monkeypatch.delenv("RATE_LIMIT_AUTH_PER_MINUTE", raising=False)
        reset_settings_cache()
