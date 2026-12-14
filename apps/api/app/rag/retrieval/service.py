"""Document ingestion and retrieval APIs."""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.exceptions import NotFoundError
from app.models.rag import Chunk, Document, Embedding
from app.rag.chunking.recursive import RecursiveTextChunker
from app.rag.embeddings.service import EmbeddingService
from app.rag.ingestion.extractors import DocumentTextExtractor
from app.rag.vector_backend import (
    LodestoneClient,
    default_client,
    lodestone_enabled,
    lodestone_search,
    vector_key,
)


@dataclass(frozen=True)
class SearchResult:
    document_id: uuid.UUID
    chunk_id: uuid.UUID
    filename: str
    text: str
    score: float
    metadata: dict


class RetrievalService:
    """High-level RAG service used by APIs and future memory components."""

    def __init__(
        self,
        db: AsyncSession,
        embedding_service: EmbeddingService | None = None,
        extractor: DocumentTextExtractor | None = None,
        chunker: RecursiveTextChunker | None = None,
        lodestone: LodestoneClient | None = None,
    ) -> None:
        settings = get_settings()
        self.db = db
        # Set only when VECTOR_BACKEND=lodestone (or a test passes one in).
        self.lodestone = lodestone or (default_client() if lodestone_enabled() else None)
        self.embedding_service = embedding_service or EmbeddingService()
        self.extractor = extractor or DocumentTextExtractor()
        self.chunker = chunker or RecursiveTextChunker(
            chunk_size=settings.rag_chunk_size,
            chunk_overlap=settings.rag_chunk_overlap,
        )

    async def ingest_document(
        self,
        *,
        filename: str,
        content: bytes,
        content_type: str,
        owner_id: uuid.UUID | None = None,
        metadata: dict | None = None,
    ) -> Document:
        extracted = self.extractor.extract(filename, content, content_type)
        combined_metadata = {**extracted.metadata, **(metadata or {})}
        checksum = hashlib.sha256(content).hexdigest()
        document = Document(
            owner_id=owner_id,
            filename=filename,
            content_type=content_type,
            checksum=checksum,
            doc_metadata=combined_metadata,
            text_preview=extracted.text[:500],
        )
        chunks = self.chunker.chunk(extracted.text, combined_metadata)
        document.chunks = [
            Chunk(
                chunk_index=chunk.index,
                text=chunk.text,
                token_count=chunk.token_count,
                start_char=chunk.start_char,
                end_char=chunk.end_char,
                chunk_metadata=chunk.metadata,
            )
            for chunk in chunks
        ]
        self.db.add(document)
        await self.db.flush()

        vectors = await self.embedding_service.embed_documents(
            [chunk.text for chunk in document.chunks]
        )
        if self.db.bind and self.db.bind.dialect.name == "postgresql":
            await self._insert_pgvector_embeddings(document.chunks, vectors)
        else:
            for chunk, vector in zip(document.chunks, vectors, strict=True):
                self.db.add(
                    Embedding(
                        chunk_id=chunk.id,
                        model=self.embedding_service.model,
                        dimension=self.embedding_service.dimension,
                        embedding=vector,
                        vector_key=vector_key(chunk.id),
                    )
                )
        await self.db.flush()
        if self.lodestone is not None:
            # After the rows are flushed, before the caller commits: a failed
            # write raises and the transaction rolls back. A crash after these
            # writes but before the commit leaves orphans in Lodestone, which
            # search ignores (no matching row).
            for chunk, vector in zip(document.chunks, vectors, strict=True):
                await self.lodestone.upsert(vector_key(chunk.id), vector)
        return document

    async def _insert_pgvector_embeddings(
        self, chunks: list[Chunk], vectors: list[list[float]]
    ) -> None:
        sql = text(
            """
            INSERT INTO embeddings (id, chunk_id, model, dimension, embedding, vector_key)
            VALUES (:id, :chunk_id, :model, :dimension, CAST(:embedding AS vector), :vector_key)
            """
        )
        for chunk, vector in zip(chunks, vectors, strict=True):
            await self.db.execute(
                sql,
                {
                    "id": uuid.uuid4(),
                    "chunk_id": chunk.id,
                    "model": self.embedding_service.model,
                    "dimension": self.embedding_service.dimension,
                    "embedding": json.dumps(vector, separators=(",", ":")),
                    "vector_key": vector_key(chunk.id),
                },
            )

    async def get_document(self, document_id: uuid.UUID) -> Document:
        result = await self.db.execute(
            select(Document)
            .options(selectinload(Document.chunks))
            .where(Document.id == document_id)
        )
        document = result.scalar_one_or_none()
        if document is None:
            raise NotFoundError("Document not found", document_id=str(document_id))
        return document

    async def delete_document(self, document_id: uuid.UUID) -> None:
        keys: list[int] = []
        if self.lodestone is not None:
            rows = await self.db.execute(
                select(Embedding.vector_key)
                .join(Chunk, Chunk.id == Embedding.chunk_id)
                .where(Chunk.document_id == document_id, Embedding.vector_key.is_not(None))
            )
            keys = [key for (key,) in rows.all() if key is not None]
        result = await self.db.execute(delete(Document).where(Document.id == document_id))
        if result.rowcount == 0:
            raise NotFoundError("Document not found", document_id=str(document_id))
        # If the caller's transaction later rolls back, these chunks are gone
        # from Lodestone but still in Postgres: unsearchable until
        # scripts/sync_lodestone.py. Deleting after the commit would instead
        # risk orphans, which are harmless; the service does not own the
        # commit, so this is the order available here.
        for key in keys:
            await self.lodestone.delete(key)  # type: ignore[union-attr]

    async def search_documents(
        self,
        *,
        query: str,
        limit: int = 5,
        metadata_filter: dict | None = None,
        owner_id: uuid.UUID | None = None,
    ) -> list[SearchResult]:
        """Semantic search over ingested chunks, scoped to ``owner_id`` when given.

        Without the scope this searched every user's documents: the endpoint
        authenticated the caller and then ignored who they were.
        """
        query_vector = await self.embedding_service.embed_query(query)
        if self.lodestone is not None:
            return await self._search_lodestone(
                query_vector, limit, metadata_filter, owner_id=owner_id
            )
        if self.db.bind and self.db.bind.dialect.name == "postgresql":
            return await self._search_postgres(
                query_vector, limit, metadata_filter, owner_id=owner_id
            )
        return await self._search_python(query_vector, limit, metadata_filter, owner_id=owner_id)

    async def get_similar_chunks(
        self,
        *,
        chunk_id: uuid.UUID,
        limit: int = 5,
        metadata_filter: dict | None = None,
    ) -> list[SearchResult]:
        result = await self.db.execute(select(Embedding).where(Embedding.chunk_id == chunk_id))
        embedding = result.scalar_one_or_none()
        if embedding is None:
            raise NotFoundError("Chunk embedding not found", chunk_id=str(chunk_id))
        return await self._search_python_or_postgres(
            embedding.embedding, limit, metadata_filter, exclude=chunk_id
        )

    async def _search_python_or_postgres(
        self,
        query_vector: list[float],
        limit: int,
        metadata_filter: dict | None,
        exclude: uuid.UUID | None = None,
    ) -> list[SearchResult]:
        if self.lodestone is not None:
            return await self._search_lodestone(query_vector, limit, metadata_filter, exclude)
        if self.db.bind and self.db.bind.dialect.name == "postgresql":
            return await self._search_postgres(query_vector, limit, metadata_filter, exclude)
        return await self._search_python(query_vector, limit, metadata_filter, exclude)

    async def _search_postgres(
        self,
        query_vector: list[float],
        limit: int,
        metadata_filter: dict | None,
        exclude: uuid.UUID | None = None,
        owner_id: uuid.UUID | None = None,
    ) -> list[SearchResult]:
        where = [
            "(CAST(:metadata_filter AS jsonb) IS NULL "
            "OR d.doc_metadata @> CAST(:metadata_filter AS jsonb) "
            "OR c.chunk_metadata @> CAST(:metadata_filter AS jsonb))"
        ]
        params: dict[str, Any] = {
            "query_vector": str(query_vector),
            "limit": limit,
            "metadata_filter": json.dumps(metadata_filter) if metadata_filter else None,
            "exclude_chunk_id": exclude,
        }
        if exclude is not None:
            where.append("c.id != :exclude_chunk_id")
        if owner_id is not None:
            where.append("d.owner_id = :owner_id")
            params["owner_id"] = owner_id
        sql = text(
            f"""
            SELECT
                d.id AS document_id,
                c.id AS chunk_id,
                d.filename AS filename,
                c.text AS text,
                1 - (e.embedding <=> CAST(:query_vector AS vector)) AS score,
                d.doc_metadata || c.chunk_metadata AS metadata
            FROM embeddings e
            JOIN chunks c ON c.id = e.chunk_id
            JOIN documents d ON d.id = c.document_id
            WHERE {" AND ".join(where)}
            ORDER BY e.embedding <=> CAST(:query_vector AS vector)
            LIMIT :limit
            """
        )
        rows = (await self.db.execute(sql, params)).mappings().all()
        return [
            SearchResult(
                document_id=row["document_id"],
                chunk_id=row["chunk_id"],
                filename=row["filename"],
                text=row["text"],
                score=float(row["score"]),
                metadata=dict(row["metadata"] or {}),
            )
            for row in rows
        ]

    async def _search_python(
        self,
        query_vector: list[float],
        limit: int,
        metadata_filter: dict | None,
        exclude: uuid.UUID | None = None,
        owner_id: uuid.UUID | None = None,
    ) -> list[SearchResult]:
        stmt = (
            select(Embedding, Chunk, Document)
            .join(Chunk, Chunk.id == Embedding.chunk_id)
            .join(Document, Document.id == Chunk.document_id)
        )
        if owner_id is not None:
            stmt = stmt.where(Document.owner_id == owner_id)
        result = await self.db.execute(stmt)
        scored: list[SearchResult] = []
        for embedding, chunk, document in result.all():
            if exclude is not None and chunk.id == exclude:
                continue
            metadata = {**(document.doc_metadata or {}), **(chunk.chunk_metadata or {})}
            if metadata_filter and not self._matches_metadata(metadata, metadata_filter):
                continue
            scored.append(
                SearchResult(
                    document_id=document.id,
                    chunk_id=chunk.id,
                    filename=document.filename,
                    text=chunk.text,
                    score=self._cosine(query_vector, embedding.embedding),
                    metadata=metadata,
                )
            )
        return sorted(scored, key=lambda item: item.score, reverse=True)[:limit]

    async def _search_lodestone(
        self,
        query_vector: list[float],
        limit: int,
        metadata_filter: dict[str, Any] | None,
        exclude: uuid.UUID | None = None,
        owner_id: uuid.UUID | None = None,
    ) -> list[SearchResult]:
        """Same filters as the pgvector path, applied after Lodestone's search.

        Metadata is matched like ``_search_python`` (doc then chunk metadata
        merged, equality per key). pgvector's ``@>`` also accepts a filter that
        only the document or only the chunk contains, so for filters naming
        keys present in both the two can differ.
        """

        def accept(embedding: Embedding, chunk: Chunk, document: Document) -> bool:
            if exclude is not None and chunk.id == exclude:
                return False
            if owner_id is not None and document.owner_id != owner_id:
                return False
            if metadata_filter:
                merged = {**(document.doc_metadata or {}), **(chunk.chunk_metadata or {})}
                return self._matches_metadata(merged, metadata_filter)
            return True

        assert self.lodestone is not None
        found = await lodestone_search(
            self.db, self.lodestone, query_vector, limit=limit, accept=accept
        )
        return [
            SearchResult(
                document_id=c.document.id,
                chunk_id=c.chunk.id,
                filename=c.document.filename,
                text=c.chunk.text,
                score=c.score,
                metadata={**(c.document.doc_metadata or {}), **(c.chunk.chunk_metadata or {})},
            )
            for c in found
        ]

    def _matches_metadata(self, metadata: dict, metadata_filter: dict) -> bool:
        return all(metadata.get(key) == value for key, value in metadata_filter.items())

    def _cosine(self, left: list[float], right: list[float]) -> float:
        dot = sum(a * b for a, b in zip(left, right, strict=False))
        left_norm = math.sqrt(sum(a * a for a in left))
        right_norm = math.sqrt(sum(b * b for b in right))
        if left_norm == 0 or right_norm == 0:
            return 0.0
        return dot / (left_norm * right_norm)
