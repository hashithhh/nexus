"""Centralized embedding service with provider replacement and caching.

The providers share one protocol. MiniLM adds optional offline semantic search.

* :class:`OpenAIEmbeddingProvider` — real semantic embeddings. Requests
  ``dimensions`` explicitly so the vector width matches the ``vector(N)``
  column and its HNSW index; ``text-embedding-3-*`` are Matryoshka models, so
  a shortened vector is a genuine prefix of the full one rather than a lossy
  projection, and no schema migration is needed to adopt them.
* :class:`LocalHashEmbeddingProvider` — deterministic bag-of-words hashing,
  for offline development and tests. It has *no* semantic content: "car" and
  "automobile" score zero similarity. Never serve real retrieval from it.

`build_embedding_provider()` picks between them. The default (``auto``)
resolves to OpenAI whenever an API key is configured and to the local MiniLM
model when that is installed, because silently
degrading real retrieval to hash matching is the more expensive mistake — the
failure is invisible and reads as bad answers rather than as a bad setup.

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
from pathlib import Path
from typing import Protocol

import httpx

from app.core import cache
from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.observability import EMBEDDING_LOOKUPS

logger = get_logger(__name__)

_CACHE_NAMESPACE = "embed"

# OpenAI accepts up to 2048 inputs per request; stay well under so a batch of
# long chunks cannot trip the per-request token ceiling instead.
_OPENAI_BATCH_SIZE = 128


class EmbeddingError(RuntimeError):
    """Raised when an embedding provider cannot produce vectors."""


class EmbeddingProvider(Protocol):
    model: str
    dimension: int

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Generate embeddings for text inputs."""


@dataclass
class LocalHashEmbeddingProvider:
    """Deterministic bag-of-words hashing embeddings for offline development.

    Similarity here is term overlap, not meaning. Kept so the test suite and a
    keyless checkout still run end to end — not as a retrieval backend.
    """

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


@dataclass
class OpenAIEmbeddingProvider:
    """OpenAI ``/v1/embeddings``, batched and retried.

    ``dimension`` is sent as the ``dimensions`` request parameter rather than
    being sliced locally, so OpenAI renormalizes the shortened vector — a
    locally truncated one is not unit length and would distort cosine distance.
    """

    model: str
    dimension: int
    api_key: str
    base_url: str = "https://api.openai.com/v1"
    timeout: float = 60.0
    max_attempts: int = 3
    # Optional httpx transport override — lets tests drive the request/retry
    # path without network, and allows a proxy or custom TLS in deployment.
    transport: httpx.AsyncBaseTransport | None = None

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors: list[list[float]] = []
        async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
            for start in range(0, len(texts), _OPENAI_BATCH_SIZE):
                batch = texts[start : start + _OPENAI_BATCH_SIZE]
                vectors.extend(await self._embed_batch(client, batch))
        return vectors

    async def _embed_batch(self, client: httpx.AsyncClient, batch: list[str]) -> list[list[float]]:
        # The API rejects empty strings; embed a single space so the caller
        # keeps its positional alignment with the input list.
        payload = {
            "model": self.model,
            "input": [text if text.strip() else " " for text in batch],
            "dimensions": self.dimension,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        last_error: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                response = await client.post(
                    f"{self.base_url}/embeddings", headers=headers, json=payload
                )
                # A 4xx that is not rate limiting is a bad request — retrying
                # just sends the same bad request again.
                if response.status_code not in (200, 429) and response.status_code < 500:
                    raise EmbeddingError(
                        f"OpenAI embeddings rejected the request "
                        f"({response.status_code}): {response.text[:200]}"
                    )
                if response.status_code != 200:
                    raise _RetryableEmbeddingError(
                        f"OpenAI embeddings returned {response.status_code}: {response.text[:200]}"
                    )
                data = response.json()
            except (httpx.HTTPError, _RetryableEmbeddingError) as e:
                last_error = e
                if attempt == self.max_attempts:
                    break
                logger.warning(
                    "embedding_request_retrying",
                    attempt=attempt,
                    max_attempts=self.max_attempts,
                    error=str(e),
                )
                continue

            items = sorted(data.get("data", []), key=lambda d: d.get("index", 0))
            if len(items) != len(batch):
                raise EmbeddingError(
                    f"OpenAI returned {len(items)} embeddings for {len(batch)} inputs"
                )
            return [[float(v) for v in item["embedding"]] for item in items]

        raise EmbeddingError(
            f"OpenAI embeddings failed after {self.max_attempts} attempts: {last_error}"
        ) from last_error


class _RetryableEmbeddingError(EmbeddingError):
    """Transient failure (429 / 5xx) worth another attempt."""


def build_embedding_provider() -> EmbeddingProvider:
    """Select an embedding provider from settings.

    ``auto`` (the default) prefers OpenAI when a key is present, then the local
    MiniLM model when it is installed, and falls back to hashing with a loud
    warning, so a keyless checkout still boots but
    nobody mistakes it for working retrieval.
    """
    settings = get_settings()
    choice = (settings.embedding_provider or "auto").strip().lower()

    if choice == "auto":
        if settings.openai_api_key:
            choice = "openai"
        elif (Path(settings.minilm_dir).expanduser() / "model_quantized.onnx").is_file():
            choice = "minilm"
        else:
            choice = "local"
        if choice == "local":
            if settings.env in ("staging", "production"):
                # A silent fallback here is the worst failure mode this app
                # has: retrieval keeps returning answers, they are just
                # wrong, and nothing in the response says why. Refuse to
                # boot instead. EMBEDDING_PROVIDER=local (not "auto") is
                # still honoured everywhere — this only blocks the *silent*
                # degrade, not a deliberate keyword-only deployment.
                raise EmbeddingError(
                    "EMBEDDING_PROVIDER=auto resolved to the non-semantic "
                    "hash provider: OPENAI_API_KEY is not configured and the "
                    "local MiniLM model is not installed. "
                    f"Refusing to serve retrieval this way in env={settings.env!r}. "
                    "Set OPENAI_API_KEY, run scripts/fetch_semantic.py, or set "
                    "EMBEDDING_PROVIDER=local "
                    "explicitly if a keyword-only deployment is intentional."
                )
            logger.warning(
                "embedding_provider_degraded",
                reason="no OPENAI_API_KEY and no local MiniLM model",
                effect="retrieval falls back to non-semantic hash embeddings",
            )

    if choice == "minilm":
        from app.rag.embeddings.minilm import load_model

        if settings.embedding_dimension != 384:
            raise EmbeddingError("MiniLM requires EMBEDDING_DIMENSION=384")
        return load_model(settings.minilm_dir)

    if choice == "openai":
        if not settings.openai_api_key:
            raise EmbeddingError("EMBEDDING_PROVIDER=openai but OPENAI_API_KEY is not configured")
        return OpenAIEmbeddingProvider(
            model=settings.embedding_model,
            dimension=settings.embedding_dimension,
            api_key=settings.openai_api_key,
        )

    if choice == "local":
        return LocalHashEmbeddingProvider(
            model=settings.embedding_local_model,
            dimension=settings.embedding_dimension,
        )

    raise EmbeddingError(
        f"Unknown embedding provider '{choice}' (expected auto|openai|local|minilm)"
    )


class EmbeddingService:
    """Embeds documents and queries behind one swappable interface."""

    def __init__(
        self, provider: EmbeddingProvider | None = None, cache_size: int | None = None
    ) -> None:
        settings = get_settings()
        self.provider = provider or build_embedding_provider()
        self.cache_size = max(
            0, settings.embedding_cache_size if cache_size is None else cache_size
        )
        self._cache: OrderedDict[str, list[float]] = OrderedDict()

    @property
    def model(self) -> str:
        return self.provider.model

    @property
    def dimension(self) -> int:
        return self.provider.dimension

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return await self._embed_cached("document", texts)

    async def embed_queries(self, texts: list[str]) -> list[list[float]]:
        return await self._embed_cached("query", texts)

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

        EMBEDDING_LOOKUPS.labels(purpose, "memory").inc(len(texts) - len(missing_keys))
        resolved: dict[str, list[float]] = {}
        if missing_texts:
            # L2: one round trip for the whole batch. Returns {} when the cache
            # is disabled or unreachable, degrading to the previous behaviour.
            unique = dict(zip(missing_keys, missing_texts, strict=True))
            shared = await cache.get_many(_CACHE_NAMESPACE, list(unique))
            EMBEDDING_LOOKUPS.labels(purpose, "duplicate").inc(len(missing_keys) - len(unique))

            still_missing_keys: list[str] = []
            still_missing_texts: list[str] = []
            for key, text in unique.items():
                hit = shared.get(key)
                if (
                    isinstance(hit, list)
                    and len(hit) == self.dimension
                    and all(type(v) in (float, int) and -1e30 < v < 1e30 for v in hit)
                ):
                    resolved[key] = hit
                    self._remember(key, hit)
                else:
                    still_missing_keys.append(key)
                    still_missing_texts.append(text)

            EMBEDDING_LOOKUPS.labels(purpose, "redis").inc(len(resolved))
            EMBEDDING_LOOKUPS.labels(purpose, "provider").inc(len(still_missing_texts))
            if still_missing_texts:
                generated = await self.provider.embed(still_missing_texts)
                fresh = dict(zip(still_missing_keys, generated, strict=True))
                resolved.update(fresh)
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
            output.append(item if item is not None else resolved[next(missing_iter)])
        return output

    def _remember(self, key: str, vector: list[float]) -> None:
        """Put a vector in the process-local LRU, evicting the oldest as needed."""
        self._cache[key] = vector
        self._cache.move_to_end(key)
        while len(self._cache) > self.cache_size:
            self._cache.popitem(last=False)

    def _cache_key(self, purpose: str, text: str) -> str:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return f"{self.provider.model}:{self.dimension}:{purpose}:{digest}"
