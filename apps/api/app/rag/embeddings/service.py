"""Centralized embedding service with provider replacement and caching.

Caching is two-tier: a process-local LRU in front of the Redis tier shared by
every replica (see `app.core.cache`). Embeddings are deterministic for a given
(model, text), so entries never go stale — and because the model name is part
of the key, changing models cannot serve vectors from the old one.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import OrderedDict
from dataclasses import dataclass
from typing import Protocol

from app.core import cache
from app.core.config import get_settings

_CACHE_NAMESPACE = "embed"


class EmbeddingProvider(Protocol):
    model: str
    dimension: int

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Generate embeddings for text inputs."""


@dataclass
class LocalHashEmbeddingProvider:
    """Deterministic bag-of-words hashing embeddings for offline development."""

    model: str
    dimension: int

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]

    def _embed_one(self, text: str) -> list[float]:
        vector = [0.0] * self.dimension
        tokens = re.findall(r"[a-zA-Z0-9]+", text.lower())
        for token in tokens:
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            index = int.from_bytes(digest[:4], "big") % self.dimension
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vector[index] += sign
        norm = math.sqrt(sum(v * v for v in vector))
        if norm == 0:
            return vector
        return [v / norm for v in vector]


class EmbeddingService:
    """Embeds documents, memories, and queries behind one swappable interface."""

    def __init__(
        self, provider: EmbeddingProvider | None = None, cache_size: int | None = None
    ) -> None:
        settings = get_settings()
        self.provider = provider or LocalHashEmbeddingProvider(
            model=settings.embedding_model,
            dimension=settings.embedding_dimension,
        )
        self.cache_size = cache_size or settings.embedding_cache_size
        self._cache: OrderedDict[str, list[float]] = OrderedDict()

    @property
    def model(self) -> str:
        return self.provider.model

    @property
    def dimension(self) -> int:
        return self.provider.dimension

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return await self._embed_cached("document", texts)

    async def embed_memories(self, texts: list[str]) -> list[list[float]]:
        return await self._embed_cached("memory", texts)

    async def embed_query(self, text: str) -> list[float]:
        return (await self._embed_cached("query", [text]))[0]

    async def _embed_cached(self, purpose: str, texts: list[str]) -> list[list[float]]:
        """Resolve embeddings through two cache tiers before calling the provider.

        L1 is this process's LRU: free, but private to one replica and lost on
        restart. L2 is Redis, shared by every replica — without it, adding
        workers behind a load balancer means each one re-embeds what its
        siblings already have. Only genuine misses reach the provider.
        """
        results: list[list[float] | None] = []
        missing_keys: list[str] = []
        missing_texts: list[str] = []
        for text in texts:
            key = self._cache_key(purpose, text)
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                results.append(cached)
            else:
                results.append(None)
                missing_keys.append(key)
                missing_texts.append(text)

        if missing_texts:
            # L2: one round trip for the whole batch. Returns {} when the cache
            # is disabled or unreachable, degrading to the previous behaviour.
            shared = await cache.get_many(_CACHE_NAMESPACE, missing_keys)

            still_missing_keys: list[str] = []
            still_missing_texts: list[str] = []
            for key, text in zip(missing_keys, missing_texts, strict=True):
                hit = shared.get(key)
                if isinstance(hit, list):
                    self._remember(key, hit)
                else:
                    still_missing_keys.append(key)
                    still_missing_texts.append(text)

            if still_missing_texts:
                generated = await self.provider.embed(still_missing_texts)
                fresh = dict(zip(still_missing_keys, generated, strict=True))
                for key, vector in fresh.items():
                    self._remember(key, vector)
                await cache.set_many(
                    _CACHE_NAMESPACE,
                    fresh,
                    ttl_seconds=get_settings().embedding_cache_ttl_seconds,
                )

        output: list[list[float]] = []
        missing_iter = iter(missing_keys)
        for item in results:
            output.append(item if item is not None else self._cache[next(missing_iter)])
        return output

    def _remember(self, key: str, vector: list[float]) -> None:
        """Put a vector in the process-local LRU, evicting the oldest as needed."""
        self._cache[key] = vector
        self._cache.move_to_end(key)
        while len(self._cache) > self.cache_size:
            self._cache.popitem(last=False)

    def _cache_key(self, purpose: str, text: str) -> str:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return f"{self.provider.model}:{purpose}:{digest}"
