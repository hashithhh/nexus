"""Document ingestion and retrieval APIs."""

from __future__ import annotations

import asyncio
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
from app.core.exceptions import NotFoundError, ValidationError
from app.models.rag import Chunk, Document, Embedding
from app.rag.chunking.recursive import RecursiveTextChunker
from app.rag.embeddings.service import EmbeddingService
from app.rag.ingestion.extractors import DocumentTextExtractor, ExtractedDocument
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
    metadata: dict[str, Any]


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
        metadata: dict[str, Any] | None = None,
    ) -> Document:
        extracted = await asyncio.to_thread(self.extractor.extract, filename, content, content_type)
        if not extracted.text:
            raise ValidationError(
                "No readable text found. For scans, upload a PDF with a text layer."
            )
        return await self.ingest_extracted(
            filename=filename,
            content_type=content_type,
            extracted=extracted,
            owner_id=owner_id,
            checksum=hashlib.sha256(content).hexdigest(),
            metadata={**(metadata or {}), "size": len(content)},
        )

    async def ingest_extracted(
        self,
        *,
        filename: str,
        content_type: str,
        extracted: ExtractedDocument,
        owner_id: uuid.UUID | None,
        checksum: str,
        metadata: dict[str, Any],
    ) -> Document:
        combined_metadata = {**metadata, **extracted.metadata}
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
        vectors = await self.embedding_service.embed_documents(
            [chunk.text for chunk in document.chunks]
        )
        self.db.add(document)
        await self.db.flush()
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

    async def get_document(self, document_id: uuid.UUID, *, owner_id: uuid.UUID) -> Document:
        result = await self.db.execute(
            select(Document)
            .options(selectinload(Document.chunks))
            .where(Document.id == document_id, Document.owner_id == owner_id)
        )
        document = result.scalar_one_or_none()
        if document is None:
            raise NotFoundError("Document not found", document_id=str(document_id))
        return document

    async def delete_document(self, document_id: uuid.UUID, *, owner_id: uuid.UUID) -> None:
        keys: list[int] = []
        if self.lodestone is not None:
            rows = await self.db.execute(
                select(Embedding.vector_key)
                .join(Chunk, Chunk.id == Embedding.chunk_id)
                .join(Document, Document.id == Chunk.document_id)
                .where(
                    Chunk.document_id == document_id,
                    Document.owner_id == owner_id,
                    Embedding.vector_key.is_not(None),
                )
            )
            keys = [key for (key,) in rows.all() if key is not None]
        result = await self.db.execute(
            delete(Document)
            .where(Document.id == document_id, Document.owner_id == owner_id)
            .returning(Document.id)
        )
        if result.scalar_one_or_none() is None:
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
        metadata_filter: dict[str, Any] | None = None,
        owner_id: uuid.UUID,
    ) -> list[SearchResult]:
        """Semantic search over the chunks of ``owner_id``'s documents.

        The owner is required: an earlier optional scope let the endpoint
        authenticate the caller and then search every user's documents.

        ``metadata_filter`` matches every backend the same way: document
        metadata merged with chunk metadata (chunk wins on a shared key), then
        each filter key must equal its value.
        """
        query_vector = await self.embedding_service.embed_query(query)
        return await self._search(query_vector, limit, metadata_filter, owner_id=owner_id)

    async def get_similar_chunks(
        self,
        *,
        chunk_id: uuid.UUID,
        owner_id: uuid.UUID,
        limit: int = 5,
        metadata_filter: dict[str, Any] | None = None,
    ) -> list[SearchResult]:
        """Chunks of ``owner_id``'s documents nearest to one of their own chunks.

        A chunk the owner does not have reads as missing, so ids from other
        accounts are neither searchable nor distinguishable from absent ones.
        """
        result = await self.db.execute(
            select(Embedding)
            .join(Chunk, Chunk.id == Embedding.chunk_id)
            .join(Document, Document.id == Chunk.document_id)
            .where(Embedding.chunk_id == chunk_id, Document.owner_id == owner_id)
        )
        embedding = result.scalar_one_or_none()
        if embedding is None:
            raise NotFoundError("Chunk embedding not found", chunk_id=str(chunk_id))
        return await self._search(
            embedding.embedding, limit, metadata_filter, owner_id=owner_id, exclude=chunk_id
        )

    async def _search(
        self,
        query_vector: list[float],
        limit: int,
        metadata_filter: dict[str, Any] | None,
        *,
        owner_id: uuid.UUID,
        exclude: uuid.UUID | None = None,
    ) -> list[SearchResult]:
        if self.lodestone is not None:
            return await self._search_lodestone(
                query_vector, limit, metadata_filter, exclude, owner_id=owner_id
            )
        if self.db.bind and self.db.bind.dialect.name == "postgresql":
            return await self._search_postgres(
                query_vector, limit, metadata_filter, exclude, owner_id=owner_id
            )
        return await self._search_python(
            query_vector, limit, metadata_filter, exclude, owner_id=owner_id
        )

    async def _search_postgres(
        self,
        query_vector: list[float],
        limit: int,
        metadata_filter: dict[str, Any] | None,
        exclude: uuid.UUID | None = None,
        *,
        owner_id: uuid.UUID,
    ) -> list[SearchResult]:
        where = ["d.owner_id = :owner_id"]
        params: dict[str, Any] = {
            "query_vector": str(query_vector),
            "limit": limit,
            "owner_id": owner_id,
        }
        if exclude is not None:
            where.append("c.id != :exclude_chunk_id")
            params["exclude_chunk_id"] = exclude
        # Same semantics as _matches_metadata: merge, then equality per key.
        # A missing key compares as JSON null, as dict.get() returns None.
        for i, (key, value) in enumerate((metadata_filter or {}).items()):
            where.append(
                f"COALESCE((d.doc_metadata || c.chunk_metadata) -> :mk{i}, 'null'::jsonb) "
                f"= CAST(:mv{i} AS jsonb)"
            )
            params[f"mk{i}"] = key
            params[f"mv{i}"] = json.dumps(value)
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
        metadata_filter: dict[str, Any] | None,
        exclude: uuid.UUID | None = None,
        *,
        owner_id: uuid.UUID,
    ) -> list[SearchResult]:
        stmt = (
            select(Embedding, Chunk, Document)
            .join(Chunk, Chunk.id == Embedding.chunk_id)
            .join(Document, Document.id == Chunk.document_id)
            .where(Document.owner_id == owner_id)
        )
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
        *,
        owner_id: uuid.UUID,
    ) -> list[SearchResult]:
        """Same filters as the pgvector path, applied after Lodestone's search."""

        def accept(embedding: Embedding, chunk: Chunk, document: Document) -> bool:
            if exclude is not None and chunk.id == exclude:
                return False
            if document.owner_id != owner_id:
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

    def _matches_metadata(self, metadata: dict[str, Any], metadata_filter: dict[str, Any]) -> bool:
        return all(metadata.get(key) == value for key, value in metadata_filter.items())

    def _cosine(self, left: list[float], right: list[float]) -> float:
        dot = sum(a * b for a, b in zip(left, right, strict=False))
        left_norm = math.sqrt(sum(a * a for a in left))
        right_norm = math.sqrt(sum(b * b for b in right))
        if left_norm == 0 or right_norm == 0:
            return 0.0
        return dot / (left_norm * right_norm)
