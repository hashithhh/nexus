"""Async Redis client (singleton, lazily created)."""

from __future__ import annotations

from typing import Any

from redis.asyncio import Redis, from_url

from app.core.config import get_settings

_client: Redis[Any] | None = None


def get_redis() -> Redis[Any]:
    """Return the shared async Redis client. Lazily created."""
    global _client
    if _client is None:
        settings = get_settings()
        _client = from_url(
            str(settings.redis_url),
            encoding="utf-8",
            decode_responses=True,
        )
    return _client


async def close_redis() -> None:
    global _client
    if _client is not None:
        # `aclose` is the modern alias; `close` exists on all supported versions.
        close = getattr(_client, "aclose", None) or _client.close
        await close()
        _client = None
