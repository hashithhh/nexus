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

    async def set(
        self, key: str, value: str, ex: int | None = None, nx: bool = False
    ) -> bool | None:
        if self.explode:
            raise ConnectionError("redis is down")
        if nx and key in self.data:
            return None
        self.data[key] = value
        return True

    async def get(self, key: str) -> str | None:
        if self.explode:
            raise ConnectionError("redis is down")
        return self.data.get(key)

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


@pytest.mark.asyncio
async def test_the_first_use_of_a_token_is_allowed(fake_redis) -> None:
    outcome = await token_revocation.consume_refresh_token("jti-6", ttl_seconds=60)
    assert outcome is token_revocation.Consumption.FIRST_USE


@pytest.mark.asyncio
async def test_a_quick_repeat_is_concurrent_and_a_late_one_is_reuse(
    fake_redis, monkeypatch
) -> None:
    await token_revocation.consume_refresh_token("jti-7", ttl_seconds=60)
    repeat = await token_revocation.consume_refresh_token("jti-7", ttl_seconds=60)
    assert repeat is token_revocation.Consumption.CONCURRENT

    monkeypatch.setattr(token_revocation, "REUSE_GRACE_SECONDS", -1)
    replay = await token_revocation.consume_refresh_token("jti-7", ttl_seconds=60)
    assert replay is token_revocation.Consumption.REUSED


@pytest.mark.asyncio
async def test_a_logged_out_token_cannot_be_consumed(fake_redis) -> None:
    await token_revocation.revoke_refresh_token("jti-8", ttl_seconds=60)
    outcome = await token_revocation.consume_refresh_token("jti-8", ttl_seconds=60)
    assert outcome is token_revocation.Consumption.REVOKED


@pytest.mark.asyncio
async def test_family_revocation_is_recorded(fake_redis) -> None:
    await token_revocation.revoke_family("fam-1", ttl_seconds=60)
    assert await token_revocation.is_family_revoked("fam-1") is True
    assert await token_revocation.is_family_revoked("fam-2") is False


@pytest.mark.asyncio
async def test_consumption_fails_open_when_redis_is_down(monkeypatch) -> None:
    token_revocation.breaker.reset()
    monkeypatch.setattr(token_revocation, "get_redis", lambda: FakeRedis(explode=True))
    try:
        outcome = await token_revocation.consume_refresh_token("jti-9", ttl_seconds=60)
        assert outcome is token_revocation.Consumption.FIRST_USE
    finally:
        token_revocation.breaker.reset()
