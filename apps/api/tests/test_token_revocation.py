"""Refresh-token revocation: the Redis denylist and its fail-open behaviour.

Mirrors the fake-Redis pattern in `test_cache.py` — same reasoning applies:
an unreachable Redis must never turn "check if this token is revoked" into a
500, and a dead Redis must not be retried on every call.
"""

from __future__ import annotations

import pytest

from app.core import token_revocation


class FakeRedis:
    """Just enough Redis: SET-with-TTL and EXISTS."""

    def __init__(self, *, explode: bool = False) -> None:
        self.data: dict[str, str] = {}
        self.explode = explode

    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        if self.explode:
            raise ConnectionError("redis is down")
        self.data[key] = value

    async def exists(self, key: str) -> int:
        if self.explode:
            raise ConnectionError("redis is down")
        return 1 if key in self.data else 0


@pytest.fixture
def fake_redis(monkeypatch):
    token_revocation.breaker.reset()
    store = FakeRedis()
    monkeypatch.setattr(token_revocation, "get_redis", lambda: store)
    yield store
    token_revocation.breaker.reset()


@pytest.mark.asyncio
async def test_a_revoked_jti_reads_as_revoked(fake_redis) -> None:
    await token_revocation.revoke_refresh_token("jti-1", ttl_seconds=3600)

    assert await token_revocation.is_refresh_token_revoked("jti-1") is True


@pytest.mark.asyncio
async def test_an_unrevoked_jti_reads_as_allowed(fake_redis) -> None:
    assert await token_revocation.is_refresh_token_revoked("never-seen") is False


@pytest.mark.asyncio
async def test_a_non_positive_ttl_is_a_no_op(fake_redis) -> None:
    """An already-expired token needs no denylist entry."""
    await token_revocation.revoke_refresh_token("jti-2", ttl_seconds=0)

    assert fake_redis.data == {}


@pytest.mark.asyncio
async def test_checks_fail_open_when_redis_is_down(monkeypatch) -> None:
    token_revocation.breaker.reset()
    monkeypatch.setattr(token_revocation, "get_redis", lambda: FakeRedis(explode=True))

    assert await token_revocation.is_refresh_token_revoked("jti-3") is False
    token_revocation.breaker.reset()


@pytest.mark.asyncio
async def test_writes_fail_open_when_redis_is_down(monkeypatch) -> None:
    token_revocation.breaker.reset()
    monkeypatch.setattr(token_revocation, "get_redis", lambda: FakeRedis(explode=True))

    await token_revocation.revoke_refresh_token("jti-4", ttl_seconds=60)  # must not raise
    token_revocation.breaker.reset()


@pytest.mark.asyncio
async def test_a_dead_redis_is_not_retried_on_every_call(monkeypatch) -> None:
    token_revocation.breaker.reset()
    attempts = 0

    def counting():
        nonlocal attempts
        attempts += 1
        return FakeRedis(explode=True)

    monkeypatch.setattr(token_revocation, "get_redis", counting)

    for _ in range(5):
        await token_revocation.is_refresh_token_revoked("jti-5")

    assert attempts == 1, "the breaker must skip a known-dead Redis"
    token_revocation.breaker.reset()
