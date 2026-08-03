"""Centralized embedding service with provider replacement and caching."""

from __future__ import annotations

import hashlib
import math
import re
from collections import OrderedDict
from dataclasses import dataclass
from typing import Protocol

from app.core.config import get_settings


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
            generated = await self.provider.embed(missing_texts)
            for key, vector in zip(missing_keys, generated, strict=True):
                self._cache[key] = vector
                self._cache.move_to_end(key)
                while len(self._cache) > self.cache_size:
                    self._cache.popitem(last=False)

        output: list[list[float]] = []
        missing_iter = iter(missing_keys)
        for item in results:
            output.append(item if item is not None else self._cache[next(missing_iter)])
        return output

    def _cache_key(self, purpose: str, text: str) -> str:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return f"{self.provider.model}:{purpose}:{digest}"
