"""Phase 7 — shared cache tier.

The point of this tier is not speed on one box; the in-process LRU already
handles that. It is that a *second replica* should not repay for work the first
one already did. So the load-bearing test is
`test_a_second_service_instance_reuses_the_shared_tier`: two EmbeddingService
objects, standing in for two workers, and the provider must be called once.

Everything else here defends the property that a cache is optional — an
unreachable Redis has to cost a recomputation, never an error.
"""

from __future__ import annotations

import json

import pytest

from app.core import cache
from app.core.breaker import CircuitBreaker
from app.core.config import reset_settings_cache
from app.rag.embeddings.service import EmbeddingService


class FakePipeline:
    def __init__(self, store: FakeRedis) -> None:
        self.store = store
        self.ops: list[tuple[str, str]] = []

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.ops.append((key, value))

    async def execute(self) -> list[bool]:
        for key, value in self.ops:
            self.store.data[key] = value
        self.store.writes += len(self.ops)
        return [True] * len(self.ops)


class FakeRedis:
    """Just enough Redis: MGET, SET-with-TTL via pipeline, DELETE."""

    def __init__(self, *, explode: bool = False) -> None:
        self.data: dict[str, str] = {}
        self.explode = explode
        self.writes = 0
        self.reads = 0

    async def mget(self, keys: list[str]) -> list[str | None]:
        if self.explode:
            raise ConnectionError("redis is down")
        self.reads += 1
        return [self.data.get(k) for k in keys]

    def pipeline(self) -> FakePipeline:
        if self.explode:
            raise ConnectionError("redis is down")
        return FakePipeline(self)

    async def delete(self, *keys: str) -> int:
        if self.explode:
            raise ConnectionError("redis is down")
        removed = 0
        for key in keys:
            removed += 1 if self.data.pop(key, None) is not None else 0
        return removed


def _enable_cache(monkeypatch) -> None:
    """Turn the cache on for tests that drive Redis without the fixture.

    Caching is disabled by default in tests (conftest), so a test that forgets
    this would short-circuit before reaching Redis and pass without exercising
    anything.
    """
    monkeypatch.setenv("CACHE_ENABLED", "true")
    reset_settings_cache()
    cache.breaker.reset()


@pytest.fixture
def fake_redis(monkeypatch):
    # Caching is off by default in tests (see conftest); these exercise it.
    monkeypatch.setenv("CACHE_ENABLED", "true")
    reset_settings_cache()
    cache.breaker.reset()
    store = FakeRedis()
    monkeypatch.setattr(cache, "get_redis", lambda: store)
    yield store
    monkeypatch.delenv("CACHE_ENABLED", raising=False)
    reset_settings_cache()


# ------------------------------------------------------------------- breaker


def test_breaker_opens_on_failure_and_resets() -> None:
    breaker = CircuitBreaker("test", cooldown_seconds=60)

    assert breaker.is_open is False
    breaker.record_failure()
    assert breaker.is_open is True
    breaker.reset()
    assert breaker.is_open is False


def test_a_zero_cooldown_breaker_never_stays_open() -> None:
    """Guards the config path where somebody disables the cooldown."""
    breaker = CircuitBreaker("test", cooldown_seconds=0)
    breaker.record_failure()
    assert breaker.is_open is False


# --------------------------------------------------------------------- cache


@pytest.mark.asyncio
async def test_round_trips_values(fake_redis) -> None:
    await cache.set_many("ns", {"a": [1.0, 2.0], "b": [3.0]}, ttl_seconds=60)

    found = await cache.get_many("ns", ["a", "b"])

    assert found == {"a": [1.0, 2.0], "b": [3.0]}


@pytest.mark.asyncio
async def test_misses_are_omitted_not_nulled(fake_redis) -> None:
    await cache.set_one("ns", "present", {"v": 1}, ttl_seconds=60)

    found = await cache.get_many("ns", ["present", "absent"])

    assert found == {"present": {"v": 1}}, "a miss must not appear as a None value"


@pytest.mark.asyncio
async def test_namespaces_do_not_collide(fake_redis) -> None:
    await cache.set_one("one", "k", "first", ttl_seconds=60)
    await cache.set_one("two", "k", "second", ttl_seconds=60)

    assert await cache.get("one", "k") == "first"
    assert await cache.get("two", "k") == "second"


@pytest.mark.asyncio
async def test_a_poisoned_entry_reads_as_a_miss(fake_redis) -> None:
    """Bad data in the cache must not take down the request that finds it."""
    fake_redis.data["cache:ns:bad"] = "{not json"

    found = await cache.get_many("ns", ["bad"])

    assert found == {}


@pytest.mark.asyncio
async def test_reads_fail_open_when_redis_is_down(monkeypatch) -> None:
    _enable_cache(monkeypatch)
    monkeypatch.setattr(cache, "get_redis", lambda: FakeRedis(explode=True))

    assert await cache.get_many("ns", ["a"]) == {}
    cache.breaker.reset()


@pytest.mark.asyncio
async def test_writes_fail_open_when_redis_is_down(monkeypatch) -> None:
    """A cache write failure must never surface to the caller."""
    _enable_cache(monkeypatch)
    monkeypatch.setattr(cache, "get_redis", lambda: FakeRedis(explode=True))

    await cache.set_one("ns", "a", [1.0], ttl_seconds=60)  # must not raise
    cache.breaker.reset()


@pytest.mark.asyncio
async def test_a_dead_redis_is_not_retried_on_every_call(monkeypatch) -> None:
    _enable_cache(monkeypatch)
    attempts = 0

    def counting():
        nonlocal attempts
        attempts += 1
        return FakeRedis(explode=True)

    monkeypatch.setattr(cache, "get_redis", counting)

    for _ in range(5):
        await cache.get_many("ns", ["a"])

    assert attempts == 1, "the breaker must skip a known-dead Redis"
    cache.breaker.reset()


@pytest.mark.asyncio
async def test_cache_can_be_switched_off(fake_redis, monkeypatch) -> None:
    monkeypatch.setenv("CACHE_ENABLED", "false")
    reset_settings_cache()
    try:
        await cache.set_one("ns", "a", [1.0], ttl_seconds=60)
        assert await cache.get("ns", "a") is None
        assert fake_redis.writes == 0
    finally:
        monkeypatch.delenv("CACHE_ENABLED", raising=False)
        reset_settings_cache()


# ----------------------------------------------------- embeddings, two tiers


class CountingProvider:
    """Records how many texts actually reached the provider."""

    model = "test-model"
    dimension = 8

    def __init__(self) -> None:
        self.embedded: list[str] = []

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.embedded.extend(texts)
        return [[float(len(t))] * self.dimension for t in texts]


@pytest.mark.asyncio
async def test_a_second_service_instance_reuses_the_shared_tier(fake_redis) -> None:
    """The whole reason this tier exists.

    Two EmbeddingService objects stand in for two replicas behind a load
    balancer. Without a shared cache the second one re-embeds everything the
    first already paid for.
    """
    first = EmbeddingService(provider=CountingProvider())
    second = EmbeddingService(provider=CountingProvider())

    expected = await first.embed_documents(["alpha", "beta"])
    result = await second.embed_documents(["alpha", "beta"])

    assert second.provider.embedded == [], "second replica must not re-embed"
    assert result == expected


@pytest.mark.asyncio
async def test_only_genuine_misses_reach_the_provider(fake_redis) -> None:
    warm = EmbeddingService(provider=CountingProvider())
    await warm.embed_documents(["known"])

    cold = EmbeddingService(provider=CountingProvider())
    await cold.embed_documents(["known", "novel"])

    assert cold.provider.embedded == ["novel"]


@pytest.mark.asyncio
async def test_a_different_model_does_not_reuse_vectors(fake_redis) -> None:
    """Model identity is part of the key, so switching models cannot serve
    vectors produced by the previous one."""
    old = CountingProvider()
    await EmbeddingService(provider=old).embed_documents(["text"])

    new = CountingProvider()
    new.model = "other-model"
    await EmbeddingService(provider=new).embed_documents(["text"])

    assert new.embedded == ["text"], "a model change must miss, not silently reuse"


@pytest.mark.asyncio
async def test_embeddings_still_work_when_the_cache_is_down(monkeypatch) -> None:
    """Degrade to the old per-process behaviour, never to an error."""
    cache.breaker.reset()
    monkeypatch.setattr(cache, "get_redis", lambda: FakeRedis(explode=True))
    service = EmbeddingService(provider=CountingProvider())

    vectors = await service.embed_documents(["alpha"])

    assert len(vectors) == 1
    assert service.provider.embedded == ["alpha"]
    cache.breaker.reset()


@pytest.mark.asyncio
async def test_shared_tier_stores_json_decodable_vectors(fake_redis) -> None:
    """Entries must be readable by a *different* process, not just this one."""
    await EmbeddingService(provider=CountingProvider()).embed_query("hello")

    stored = [json.loads(v) for v in fake_redis.data.values()]

    assert stored and all(isinstance(v, list) for v in stored)


@pytest.mark.asyncio
async def test_duplicate_misses_preserve_order_and_charge_once(fake_redis):
    provider = CountingProvider()
    service = EmbeddingService(provider=provider, cache_size=0)
    vectors = await service.embed_documents(["x", "alpha", "x"])
    assert provider.embedded == ["x", "alpha"]
    assert vectors[0] == vectors[2] != vectors[1]
    assert fake_redis.writes == 2
    assert not service._cache


@pytest.mark.asyncio
async def test_invalid_cached_dimension_is_repaired(fake_redis):
    provider = CountingProvider()
    service = EmbeddingService(provider=provider, cache_size=0)
    await service.embed_query("q")
    key = next(iter(fake_redis.data))
    fake_redis.data[key] = "[0,1]"
    assert len(await service.embed_query("q")) == provider.dimension
    assert provider.embedded == ["q", "q"]
    assert len(json.loads(fake_redis.data[key])) == provider.dimension
