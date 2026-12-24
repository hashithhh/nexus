"""Optional Lodestone backend for document-chunk vector search.

With ``VECTOR_BACKEND=lodestone`` every chunk vector is also written to a
``lodestone_server`` (github.com/hashithhh/lodestone, HTTP API v1), and the two
document-search paths (``RetrievalService`` and ``DocumentChunkRetriever``) ask
Lodestone for nearest neighbours instead of running pgvector's ``<=>``.

Postgres stays the system of record:

* Vectors are still stored in ``embeddings.embedding``. Lodestone holds a
  derived copy and can be rebuilt from Postgres (``scripts/sync_lodestone.py``).
* A Lodestone hit is only a candidate. It is looked up in Postgres by
  ``embeddings.vector_key`` and kept only if its row exists and passes the
  caller's filters (owner, metadata, embedding model). So a vector left in
  Lodestone after its row was deleted or rolled back is harmless.
* The opposite case, a row whose vector never reached Lodestone (a crash
  between the two writes), makes that chunk unsearchable until a sync. That is
  the price of two stores without a distributed transaction.

Lodestone cannot filter (its metadata is opaque bytes), so filtering happens
after the search: ask for ``limit * overfetch`` hits, filter, and if fewer than
``limit`` survive, ask again for 4x as many, up to ``lodestone_max_k``. For a
selective filter (one owner among many) that can still return fewer than
``limit`` results where pgvector, which filters inside the query, would not.

Lodestone runs with ``--metric ip`` and receives L2-normalised vectors, so its
distance is ``-cosine`` and ``score = -distance`` matches pgvector's
``1 - (a <=> b)``.
"""

from __future__ import annotations

import asyncio
import math
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.core.config import get_settings
from app.models.rag import Chunk, Document, Embedding


class LodestoneError(RuntimeError):
    """Lodestone refused a request or could not be reached."""


def vector_key(chunk_id: uuid.UUID) -> int:
    """Lodestone id for a chunk: the top 63 bits of its UUID.

    63 rather than 64 so it fits Postgres's signed BIGINT. For uuid4 chunk ids
    that leaves 59 random bits (4 of the 63 are the version nibble); the unique
    index on ``embeddings.vector_key`` turns the (about 1 in 10^8 at 100k
    chunks) chance of a collision into a
    loud insert error instead of a wrong search result.
    """
    return chunk_id.int >> 65


def normalise(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vector))
    if norm == 0:
        return list(vector)
    return [v / norm for v in vector]


def lodestone_enabled() -> bool:
    return get_settings().vector_backend == "lodestone"


class LodestoneClient:
    """Async client for lodestone_server's HTTP API v1 (docs/api.md there).

    A 200 on upsert or delete means the write is durable on the server (its
    fdatasync returned). Any other outcome raises :class:`LodestoneError`, so
    the caller's Postgres transaction rolls back instead of committing a row
    whose vector may be missing.
    """

    def __init__(
        self,
        base_url: str | None = None,
        *,
        timeout: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        settings = get_settings()
        self._client = httpx.AsyncClient(
            base_url=base_url or settings.lodestone_url,
            timeout=timeout if timeout is not None else settings.lodestone_timeout_seconds,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        try:
            response = await self._client.request(method, path, json=body)
        except httpx.HTTPError as exc:
            raise LodestoneError(f"lodestone {method} {path}: {exc}") from exc
        if response.status_code == 404 and method == "DELETE":
            return None  # not live: nothing to delete
        if response.status_code != 200:
            raise LodestoneError(
                f"lodestone {method} {path}: HTTP {response.status_code} {response.text[:200]}"
            )
        return response.json()

    async def upsert(self, key: int, vector: list[float]) -> None:
        await self._call("PUT", f"/v1/vectors/{key}", {"vector": normalise(vector)})

    async def delete(self, key: int) -> None:
        await self._call("DELETE", f"/v1/vectors/{key}")

    async def search(self, vector: list[float], k: int, ef: int) -> list[tuple[int, float]]:
        body = {"vector": normalise(vector), "k": k, "ef": max(ef, k)}
        data = await self._call("POST", "/v1/search", body)
        return [(int(hit["id"]), float(hit["distance"])) for hit in data["hits"]]


async def delete_vectors(
    client: LodestoneClient, keys: list[int], *, attempts: int = 3
) -> list[int]:
    """Delete ``keys`` from Lodestone, retrying each a few times.

    Returns the keys still present after the last attempt. A key that is
    already gone counts as deleted (the client treats a DELETE 404 as done).
    """
    failed: list[int] = []
    for key in keys:
        for attempt in range(attempts):
            try:
                await client.delete(key)
                break
            except LodestoneError:
                if attempt == attempts - 1:
                    failed.append(key)
                else:
                    await asyncio.sleep(0.2 * 2**attempt)
    return failed


_shared_client: LodestoneClient | None = None


def default_client() -> LodestoneClient:
    """Process-wide client, so connections are reused across requests."""
    global _shared_client
    if _shared_client is None:
        _shared_client = LodestoneClient()
    return _shared_client


@dataclass(frozen=True)
class Candidate:
    embedding: Embedding
    chunk: Chunk
    document: Document
    score: float  # cosine similarity, comparable with pgvector's 1 - (a <=> b)


Accept = Callable[[Embedding, Chunk, Document], bool]


async def lodestone_search(
    db: AsyncSession,
    client: LodestoneClient,
    query_vector: list[float],
    *,
    limit: int,
    accept: Accept,
) -> list[Candidate]:
    """Nearest chunks from Lodestone, filtered against Postgres, best first."""
    settings = get_settings()
    max_k = settings.lodestone_max_k
    k = min(max(limit * settings.lodestone_overfetch, limit), max_k)
    while True:
        hits = await client.search(query_vector, k=k, ef=settings.lodestone_ef)
        survivors = await _resolve(db, hits, accept)
        exhausted = len(hits) < k  # Lodestone has nothing further to give
        if len(survivors) >= limit or exhausted or k >= max_k:
            return survivors[:limit]
        k = min(k * 4, max_k)


async def _resolve(
    db: AsyncSession, hits: list[tuple[int, float]], accept: Accept
) -> list[Candidate]:
    if not hits:
        return []
    keys = [key for key, _ in hits]
    rows = await db.execute(
        select(Embedding, Chunk, Document)
        .join(Chunk, Chunk.id == Embedding.chunk_id)
        .join(Document, Document.id == Chunk.document_id)
        .where(Embedding.vector_key.in_(keys))
        # The stored vector is not needed (Lodestone gave the distance) and is
        # the costliest column to load: 384 floats parsed per candidate.
        .options(defer(Embedding.embedding))
    )
    by_key = {
        embedding.vector_key: (embedding, chunk, document)
        for embedding, chunk, document in rows.all()
    }
    out: list[Candidate] = []
    for key, distance in hits:  # Lodestone's order: nearest first
        row = by_key.get(key)
        if row is None:
            continue  # orphan: row deleted or never committed
        embedding, chunk, document = row
        if accept(embedding, chunk, document):
            out.append(Candidate(embedding, chunk, document, score=-distance))
    return out
