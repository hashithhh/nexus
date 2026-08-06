"""Reindex logic: stale detection and rewrite.

The script itself is a CLI, but its two workers are plain async functions over
a session, so they are testable against the in-memory SQLite DB the rest of the
suite uses. What matters is that a row written by the old model is found and
rewritten, and that a row already on the current model is left alone — a
reindex that silently skips rows leaves retrieval broken in exactly the way it
was supposed to fix.
"""

from __future__ import annotations

import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

import pytest

from app.models.rag import Chunk, Document, Embedding, Memory
from app.rag.embeddings.service import EmbeddingService

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.reindex_embeddings import (
    _count_stale,
    _reindex_chunks,
    _reindex_memories,
)

NEW_MODEL = "text-embedding-3-small"
OLD_MODEL = "local-hash-embedding-v1"
REWRITTEN = [9.0, 9.0, 9.0, 9.0]


@dataclass
class StubProvider:
    """Returns a constant recognisable vector so rewrites are visible."""

    model: str = NEW_MODEL
    dimension: int = 4

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [list(REWRITTEN) for _ in texts]


def _service() -> EmbeddingService:
    return EmbeddingService(provider=StubProvider())


async def _make_chunk(db, *, model: str) -> Embedding:
    document = Document(
        filename="notes.txt",
        content_type="text/plain",
        checksum=uuid.uuid4().hex,
        doc_metadata={},
    )
    db.add(document)
    await db.flush()
    chunk = Chunk(
        document_id=document.id,
        chunk_index=0,
        text="the mitochondria is the powerhouse of the cell",
        token_count=8,
        start_char=0,
        end_char=46,
        chunk_metadata={},
    )
    db.add(chunk)
    await db.flush()
    embedding = Embedding(
        chunk_id=chunk.id, model=model, dimension=4, embedding=[0.1, 0.2, 0.3, 0.4]
    )
    db.add(embedding)
    await db.flush()
    return embedding


@pytest.mark.asyncio
async def test_counts_only_stale_rows(db_session):
    await _make_chunk(db_session, model=OLD_MODEL)
    await _make_chunk(db_session, model=NEW_MODEL)
    db_session.add(
        Memory(content="user prefers dark mode", embedding_model=OLD_MODEL, embedding=[0.1] * 4)
    )
    db_session.add(
        Memory(content="user is based in Berlin", embedding_model=NEW_MODEL, embedding=[0.1] * 4)
    )
    await db_session.commit()

    chunks, memories = await _count_stale(db_session, NEW_MODEL)
    assert chunks == 1
    assert memories == 1


@pytest.mark.asyncio
async def test_memory_without_vector_counts_as_stale(db_session):
    db_session.add(Memory(content="never embedded", embedding_model=None, embedding=None))
    await db_session.commit()

    _, memories = await _count_stale(db_session, NEW_MODEL)
    assert memories == 1


@pytest.mark.asyncio
async def test_rewrites_stale_chunk_and_stamps_model(db_session):
    stale = await _make_chunk(db_session, model=OLD_MODEL)
    await db_session.commit()

    progress = await _reindex_chunks(db_session, _service(), batch_size=128, reindex_all=False)

    assert progress.rewritten == 1
    await db_session.refresh(stale)
    assert stale.embedding == REWRITTEN
    assert stale.model == NEW_MODEL
    assert stale.dimension == 4


@pytest.mark.asyncio
async def test_leaves_current_chunk_untouched(db_session):
    fresh = await _make_chunk(db_session, model=NEW_MODEL)
    await db_session.commit()

    progress = await _reindex_chunks(db_session, _service(), batch_size=128, reindex_all=False)

    assert progress.rewritten == 0
    await db_session.refresh(fresh)
    assert fresh.embedding == [0.1, 0.2, 0.3, 0.4]


@pytest.mark.asyncio
async def test_rewrites_stale_memory(db_session):
    memory = Memory(
        content="user prefers dark mode", embedding_model=OLD_MODEL, embedding=[0.1] * 4
    )
    db_session.add(memory)
    await db_session.commit()

    progress = await _reindex_memories(db_session, _service(), batch_size=128, reindex_all=False)

    assert progress.rewritten == 1
    await db_session.refresh(memory)
    assert memory.embedding == REWRITTEN
    assert memory.embedding_model == NEW_MODEL
    assert memory.embedding_dimension == 4


@pytest.mark.asyncio
async def test_reindex_is_idempotent(db_session):
    await _make_chunk(db_session, model=OLD_MODEL)
    await db_session.commit()

    first = await _reindex_chunks(db_session, _service(), batch_size=128, reindex_all=False)
    second = await _reindex_chunks(db_session, _service(), batch_size=128, reindex_all=False)

    assert first.rewritten == 1
    assert second.rewritten == 0


@pytest.mark.asyncio
async def test_pages_through_batches_without_repeating(db_session):
    """A batch smaller than the page size must terminate, not loop."""
    for _ in range(5):
        await _make_chunk(db_session, model=OLD_MODEL)
    await db_session.commit()

    progress = await _reindex_chunks(db_session, _service(), batch_size=2, reindex_all=False)

    assert progress.rewritten == 5


@pytest.mark.asyncio
async def test_reindex_all_rewrites_current_rows_too(db_session):
    fresh = await _make_chunk(db_session, model=NEW_MODEL)
    await db_session.commit()

    progress = await _reindex_chunks(db_session, _service(), batch_size=128, reindex_all=True)

    assert progress.rewritten == 1
    await db_session.refresh(fresh)
    assert fresh.embedding == REWRITTEN
