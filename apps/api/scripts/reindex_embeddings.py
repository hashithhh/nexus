"""Re-embed rows whose vectors were written by a different model.

Switching `EMBEDDING_PROVIDER` does not invalidate anything on its own: the old
vectors are still 384 floats and still satisfy the `vector(384)` column, so
nothing errors. They are simply meaningless under the new model — cosine
distance between a hash vector and an OpenAI vector is noise. Retrieval keeps
working and keeps returning the wrong chunks.

This script finds rows whose recorded model differs from the active one and
re-embeds them from their source text. With VECTOR_BACKEND=lodestone, run
scripts/sync_lodestone.py afterwards: this script rewrites Postgres only.

Usage (from apps/api, with the venv active)::

    python scripts/reindex_embeddings.py --dry-run     # report only
    python scripts/reindex_embeddings.py               # re-embed stale rows
    python scripts/reindex_embeddings.py --all         # re-embed everything

Safe to interrupt and re-run: each batch commits on its own, and a row stops
matching the stale filter once it has been rewritten.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import dispose_engine, get_session_factory
from app.models.rag import Chunk, Embedding, Memory
from app.rag.embeddings.service import EmbeddingService


@dataclass
class Progress:
    scanned: int = 0
    rewritten: int = 0


def _fatal(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(1)


async def _reindex_chunks(
    db: AsyncSession, service: EmbeddingService, batch_size: int, reindex_all: bool
) -> Progress:
    """Re-embed document chunks. Source text is on `chunks`, vectors on `embeddings`."""
    progress = Progress()
    offset = 0
    while True:
        stmt = (
            select(Embedding, Chunk.text)
            .join(Chunk, Chunk.id == Embedding.chunk_id)
            .order_by(Embedding.id)
            .limit(batch_size)
        )
        # --all has no shrinking filter, so it pages through with an offset;
        # the stale filter re-selects from the start each time instead.
        stmt = stmt.offset(offset) if reindex_all else stmt.where(Embedding.model != service.model)

        rows = (await db.execute(stmt)).all()
        if not rows:
            break

        vectors = await service.embed_documents([text for _, text in rows])
        for (embedding_row, _), vector in zip(rows, vectors, strict=True):
            embedding_row.embedding = vector
            embedding_row.model = service.model
            embedding_row.dimension = service.dimension
        await db.commit()

        progress.scanned += len(rows)
        progress.rewritten += len(rows)
        print(f"  chunks: {progress.rewritten} re-embedded", flush=True)

        if reindex_all:
            offset += len(rows)
        if len(rows) < batch_size:
            break

    return progress


async def _reindex_memories(
    db: AsyncSession, service: EmbeddingService, batch_size: int, reindex_all: bool
) -> Progress:
    """Re-embed memories. Content and vector live on the same row."""
    progress = Progress()
    offset = 0
    while True:
        stmt = select(Memory).order_by(Memory.id).limit(batch_size)
        if reindex_all:
            stmt = stmt.offset(offset)
        else:
            stmt = stmt.where(_stale_memory_filter(service.model))

        rows = list((await db.execute(stmt)).scalars().all())
        if not rows:
            break

        vectors = await service.embed_memories([m.content for m in rows])
        for memory, vector in zip(rows, vectors, strict=True):
            memory.embedding = vector
            memory.embedding_model = service.model
            memory.embedding_dimension = service.dimension
        await db.commit()

        progress.scanned += len(rows)
        progress.rewritten += len(rows)
        print(f"  memories: {progress.rewritten} re-embedded", flush=True)

        if reindex_all:
            offset += len(rows)
        if len(rows) < batch_size:
            break

    return progress


def _stale_memory_filter(model: str):
    """A memory needs re-embedding if it came from another model or has no vector."""
    return or_(
        Memory.embedding_model != model,
        Memory.embedding_model.is_(None),
        Memory.embedding.is_(None),
    )


async def _count_stale(db: AsyncSession, model: str) -> tuple[int, int]:
    chunks = (
        await db.execute(
            select(func.count()).select_from(Embedding).where(Embedding.model != model)
        )
    ).scalar_one()
    memories = (
        await db.execute(
            select(func.count()).select_from(Memory).where(_stale_memory_filter(model))
        )
    ).scalar_one()
    return int(chunks), int(memories)


async def main() -> None:
    parser = argparse.ArgumentParser(description="Re-embed stale vectors.")
    parser.add_argument("--dry-run", action="store_true", help="report what would change")
    parser.add_argument(
        "--all", dest="reindex_all", action="store_true", help="re-embed every row, not just stale"
    )
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument(
        "--force",
        action="store_true",
        help="allow reindexing into the non-semantic local hash provider",
    )
    args = parser.parse_args()

    settings = get_settings()
    service = EmbeddingService()

    print(f"active provider : {type(service.provider).__name__}")
    print(f"active model    : {service.model} ({service.dimension} dims)")

    if service.dimension != settings.embedding_dimension:
        _fatal(
            f"provider dimension {service.dimension} != configured "
            f"{settings.embedding_dimension}; the vector column would reject these rows"
        )

    if service.model == settings.embedding_local_model and not args.force:
        _fatal(
            "active provider is the local hash provider, which has no semantic "
            "content — reindexing into it would destroy real embeddings. Set "
            "OPENAI_API_KEY (or EMBEDDING_PROVIDER=openai), or pass --force if "
            "this is genuinely what you want."
        )

    factory = get_session_factory()
    try:
        async with factory() as db:
            stale_chunks, stale_memories = await _count_stale(db, service.model)
            print(f"stale chunks    : {stale_chunks}")
            print(f"stale memories  : {stale_memories}")

            if args.dry_run:
                print("\ndry run — nothing written.")
                return
            if not args.reindex_all and not stale_chunks and not stale_memories:
                print("\nnothing to do; every row already matches the active model.")
                return

            print("\nre-embedding…")
            chunks = await _reindex_chunks(db, service, args.batch_size, args.reindex_all)
            memories = await _reindex_memories(db, service, args.batch_size, args.reindex_all)
            print(
                f"\ndone. {chunks.rewritten} chunk vectors and "
                f"{memories.rewritten} memory vectors rewritten."
            )
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
