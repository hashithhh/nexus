"""Shared cache across replicas, backed by Redis.

The app already caches embeddings in-process (`rag/embeddings/service.py`).
That is fast but private: every replica pays for the same embedding
independently, and every restart starts cold. Once there is a load balancer in
front of more than one worker, the hit rate of a per-process cache falls off
roughly as 1/N for exactly the workload it was meant to help.

This is the shared tier behind it. Values are JSON, keys are namespaced, and
every entry carries a TTL — a cache without expiry is a memory leak with good
manners.

Like the rate limiter, it fails open and is circuit-broken: a cache is by
definition optional, so an unreachable Redis must cost a recomputation, never
an error, and must not add a connection timeout to every subsequent request.
"""

from __future__ import annotations

import json
from typing import Any

from app.core.breaker import CircuitBreaker
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.redis import get_redis

logger = get_logger(__name__)

_KEY_PREFIX = "cache"
breaker = CircuitBreaker("cache")


def _key(namespace: str, key: str) -> str:
    return f"{_KEY_PREFIX}:{namespace}:{key}"


def _available() -> bool:
    return get_settings().cache_enabled and not breaker.is_open


async def get_many(namespace: str, keys: list[str]) -> dict[str, Any]:
    """Fetch several keys at once. Missing and undecodable entries are omitted.

    One round trip regardless of key count — a per-key loop would make the
    cache slower than the work it is avoiding for large batches.
    """
    if not keys or not _available():
        return {}

    try:
        redis = get_redis()
        raw = await redis.mget([_key(namespace, k) for k in keys])
    except Exception as exc:
        breaker.record_failure()
        logger.warning("cache_unavailable", error=str(exc), namespace=namespace)
        return {}

    found: dict[str, Any] = {}
    for key, value in zip(keys, raw, strict=True):
        if value is None:
            continue
        try:
            found[key] = json.loads(value)
        except (TypeError, ValueError):
            # Poisoned or stale-format entry: treat as a miss and let it be
            # overwritten, rather than failing the request that found it.
            logger.warning("cache_entry_undecodable", namespace=namespace, key=key)
    return found


async def set_many(namespace: str, values: dict[str, Any], *, ttl_seconds: int) -> None:
    """Store several values with a TTL. Best effort — failures are swallowed."""
    if not values or not _available() or ttl_seconds <= 0:
        return

    try:
        redis = get_redis()
        pipe = redis.pipeline()
        for key, value in values.items():
            pipe.set(_key(namespace, key), json.dumps(value), ex=ttl_seconds)
        await pipe.execute()
    except Exception as exc:
        breaker.record_failure()
        logger.warning("cache_write_failed", error=str(exc), namespace=namespace)


async def get(namespace: str, key: str) -> Any | None:
    """Fetch one value, or ``None`` on a miss."""
    found = await get_many(namespace, [key])
    return found.get(key)


async def set_one(namespace: str, key: str, value: Any, *, ttl_seconds: int) -> None:
    """Store one value with a TTL."""
    await set_many(namespace, {key: value}, ttl_seconds=ttl_seconds)


async def invalidate(namespace: str, keys: list[str]) -> None:
    """Drop keys from the shared tier. Best effort."""
    if not keys or not _available():
        return
    try:
        redis = get_redis()
        await redis.delete(*[_key(namespace, k) for k in keys])
    except Exception as exc:
        breaker.record_failure()
        logger.warning("cache_invalidate_failed", error=str(exc), namespace=namespace)
