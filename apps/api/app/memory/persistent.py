"""PostgreSQL-backed memory persistence: CRUD + pgvector similarity search.

This service owns everything that touches the `memories` table — embedding on
write, pgvector search on read, and the SQLite fallback used by tests. The
intelligence layers built on top of it live in sibling modules:

* `extraction.py` — turns conversation turns into memory candidates.
* `evolution.py`  — dedup / contradiction / merge / decay before writes.
* `ranking.py`    — composite (similarity + importance + recency) scoring.
* `fusion.py`     — LLM-ready context building.
* `pipeline.py`   — composes all of the above.
"""

from __future__ import annotations

import json
import math
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import NotFoundError
from app.core.pii import redact_pii
from app.models.rag import Memory
from app.rag.embeddings.service import EmbeddingService


@dataclass(frozen=True)
class MemorySearchResult:
    memory: Memory
    score: float


class PersistentMemoryService:
    """Durable memory CRUD, extraction, and semantic retrieval."""

    def __init__(
        self,
        db: AsyncSession,
        embedding_service: EmbeddingService | None = None,
    ) -> None:
        self.db = db
        self.embedding_service = embedding_service or EmbeddingService()

    async def create_memory(
        self,
        *,
        content: str,
        memory_type: str = "semantic",
        owner_id: uuid.UUID | None = None,
        metadata: dict[str, Any] | None = None,
        importance: float = 0.5,
    ) -> Memory:
        normalized = content.strip()
        memory_metadata = {**(metadata or {}), "importance": importance}
        if get_settings().pii_redaction_enabled:
            redaction = redact_pii(normalized)
            if redaction.count:
                # Redact before embedding, not just before storage — PII
                # embedded into the vector would still be recoverable via
                # similarity search even with the stored text scrubbed.
                normalized = redaction.text
                memory_metadata["pii_redacted"] = True
                memory_metadata["pii_categories"] = redaction.categories
        vector = await self.embedding_service.embed_memories([normalized])
        memory = Memory(
            id=uuid.uuid4(),
            owner_id=owner_id,
            memory_type=memory_type,
            content=normalized,
            memory_metadata=memory_metadata,
            embedding=vector[0],
            embedding_model=self.embedding_service.model,
            embedding_dimension=self.embedding_service.dimension,
        )
        if self._is_postgres:
            await self._insert_pgvector_memory(memory)
            created = await self.get_memory(memory.id)
            return created
        self.db.add(memory)
        await self.db.flush()
        return memory

    async def update_memory(
        self,
        memory_id: uuid.UUID,
        *,
        content: str | None = None,
        memory_type: str | None = None,
        metadata: dict[str, Any] | None = None,
        importance: float | None = None,
    ) -> Memory:
        memory = await self.get_memory(memory_id)
        next_content = content.strip() if content is not None else memory.content
        next_embedding = memory.embedding
        next_model = memory.embedding_model
        next_dimension = memory.embedding_dimension
        pii_categories: list[str] = []
        if content is not None:
            if get_settings().pii_redaction_enabled:
                redaction = redact_pii(next_content)
                if redaction.count:
                    next_content = redaction.text
                    pii_categories = redaction.categories
            next_embedding = (await self.embedding_service.embed_memories([next_content]))[0]
            next_model = self.embedding_service.model
            next_dimension = self.embedding_service.dimension
        next_type = memory_type or memory.memory_type
        next_metadata = dict(memory.memory_metadata or {})
        if metadata is not None:
            next_metadata.update(metadata)
        if importance is not None:
            next_metadata["importance"] = importance
        if pii_categories:
            next_metadata["pii_redacted"] = True
            next_metadata["pii_categories"] = pii_categories
        if self._is_postgres:
            await self._update_pgvector_memory(
                memory_id=memory.id,
                content=next_content,
                memory_type=next_type,
                metadata=next_metadata,
                embedding=next_embedding or [],
                embedding_model=next_model,
                embedding_dimension=next_dimension,
            )
            # Expire only the row the raw SQL update touched; expire_all()
            # would leave every other loaded instance primed to lazy-load
            # synchronously (MissingGreenlet) on next attribute access. The
            # get_memory select re-loads this instance, so callers holding
            # the same identity-mapped object see fresh values.
            self.db.expire(memory)
            return await self.get_memory(memory_id)

        memory.content = next_content
        memory.memory_type = next_type
        memory.memory_metadata = next_metadata
        memory.embedding = next_embedding
        memory.embedding_model = next_model
        memory.embedding_dimension = next_dimension
        memory.updated_at = datetime.now(UTC)
        await self.db.flush()
        return memory

    async def delete_memory(self, memory_id: uuid.UUID, owner_id: uuid.UUID | None = None) -> None:
        conditions = [Memory.id == memory_id]
        if owner_id is not None:
            conditions.append(Memory.owner_id == owner_id)
        result = await self.db.execute(delete(Memory).where(*conditions))
        if result.rowcount == 0:
            raise NotFoundError("Memory not found", memory_id=str(memory_id))

    async def get_memory(self, memory_id: uuid.UUID, owner_id: uuid.UUID | None = None) -> Memory:
        conditions = [Memory.id == memory_id]
        if owner_id is not None:
            conditions.append(Memory.owner_id == owner_id)
        memory = (await self.db.execute(select(Memory).where(*conditions))).scalar_one_or_none()
        if memory is None:
            raise NotFoundError("Memory not found", memory_id=str(memory_id))
        return memory

    async def list_memories(
        self,
        *,
        owner_id: uuid.UUID | None = None,
        memory_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Memory], int]:
        conditions = []
        if owner_id is not None:
            conditions.append(Memory.owner_id == owner_id)
        if memory_type is not None:
            conditions.append(Memory.memory_type == memory_type)

        query = select(Memory).order_by(Memory.created_at.desc()).limit(limit).offset(offset)
        count_query = select(func.count()).select_from(Memory)
        if conditions:
            query = query.where(*conditions)
            count_query = count_query.where(*conditions)
        total = int((await self.db.execute(count_query)).scalar_one())
        memories = list((await self.db.execute(query)).scalars().all())
        return memories, total

    async def search_memories(
        self,
        *,
        query: str,
        owner_id: uuid.UUID | None = None,
        workspace_ids: list[uuid.UUID] | None = None,
        memory_type: str | None = None,
        top_k: int | None = None,
        score_threshold: float | None = None,
    ) -> list[MemorySearchResult]:
        """Vector search over memories.

        When ``workspace_ids`` is given, memories shared with any of those
        workspaces (team memory) are returned in addition to the caller's own,
        i.e. the scope is ``owner_id = :owner_id OR workspace_id IN (...)``.
        The caller is responsible for passing only workspaces the user may
        read (RBAC is enforced upstream), so no memory can leak across teams.
        """
        settings = get_settings()
        limit = top_k or settings.memory_retrieval_top_k
        threshold = (
            settings.memory_retrieval_score_threshold
            if score_threshold is None
            else score_threshold
        )
        query_vector = await self.embedding_service.embed_query(query)
        if self._is_postgres:
            results = await self._search_pgvector(
                query_vector=query_vector,
                owner_id=owner_id,
                workspace_ids=workspace_ids,
                memory_type=memory_type,
                limit=limit,
            )
        else:
            results = await self._search_python(
                query_vector=query_vector,
                owner_id=owner_id,
                workspace_ids=workspace_ids,
                memory_type=memory_type,
                limit=limit,
            )
        # Similarity-only ordering and threshold. Composite relevance ranking
        # (importance + recency, dedup) is `MemoryRanker`'s job.
        return sorted(
            [result for result in results if result.score >= threshold],
            key=lambda result: result.score,
            reverse=True,
        )

    async def _insert_pgvector_memory(self, memory: Memory) -> None:
        sql = text(
            """
            INSERT INTO memories (
                id, owner_id, memory_type, content, memory_metadata, embedding,
                embedding_model, embedding_dimension
            )
            VALUES (
                :id, :owner_id, :memory_type, :content, CAST(:memory_metadata AS jsonb),
                CAST(:embedding AS vector), :embedding_model, :embedding_dimension
            )
            """
        )
        await self.db.execute(
            sql,
            {
                "id": memory.id,
                "owner_id": memory.owner_id,
                "memory_type": memory.memory_type,
                "content": memory.content,
                "memory_metadata": json.dumps(memory.memory_metadata),
                "embedding": json.dumps(memory.embedding, separators=(",", ":")),
                "embedding_model": memory.embedding_model,
                "embedding_dimension": memory.embedding_dimension,
            },
        )
        await self.db.flush()

    async def _update_pgvector_memory(
        self,
        *,
        memory_id: uuid.UUID,
        content: str,
        memory_type: str,
        metadata: dict[str, Any],
        embedding: list[float],
        embedding_model: str | None,
        embedding_dimension: int | None,
    ) -> None:
        sql = text(
            """
            UPDATE memories
            SET memory_type = :memory_type,
                content = :content,
                memory_metadata = CAST(:memory_metadata AS jsonb),
                embedding = CAST(:embedding AS vector),
                embedding_model = :embedding_model,
                embedding_dimension = :embedding_dimension,
                updated_at = now()
            WHERE id = :id
            """
        )
        await self.db.execute(
            sql,
            {
                "id": memory_id,
                "memory_type": memory_type,
                "content": content,
                "memory_metadata": json.dumps(metadata),
                "embedding": json.dumps(embedding, separators=(",", ":")),
                "embedding_model": embedding_model,
                "embedding_dimension": embedding_dimension,
            },
        )
        await self.db.flush()

    async def _search_pgvector(
        self,
        *,
        query_vector: list[float],
        owner_id: uuid.UUID | None,
        workspace_ids: list[uuid.UUID] | None = None,
        memory_type: str | None,
        limit: int,
    ) -> list[MemorySearchResult]:
        where = ["embedding IS NOT NULL"]
        params: dict[str, Any] = {
            "query_vector": json.dumps(query_vector, separators=(",", ":")),
            "owner_id": owner_id,
            "memory_type": memory_type,
            "limit": limit,
        }
        # Scope is (owner's own) OR (shared with a workspace the user reads).
        scope: list[str] = []
        if owner_id is not None:
            scope.append("owner_id = :owner_id")
        if workspace_ids:
            placeholders = []
            for i, ws_id in enumerate(workspace_ids):
                key = f"ws_{i}"
                params[key] = ws_id
                placeholders.append(f":{key}")
            scope.append(f"workspace_id IN ({', '.join(placeholders)})")
        if scope:
            where.append(f"({' OR '.join(scope)})")
        if memory_type is not None:
            where.append("memory_type = :memory_type")
        rows = (
            (
                await self.db.execute(
                    text(
                        f"""
                    SELECT id, 1 - (embedding <=> CAST(:query_vector AS vector)) AS score
                    FROM memories
                    WHERE {" AND ".join(where)}
                    ORDER BY embedding <=> CAST(:query_vector AS vector)
                    LIMIT :limit
                    """
                    ),
                    params,
                )
            )
            .mappings()
            .all()
        )
        output: list[MemorySearchResult] = []
        for row in rows:
            memory = await self.get_memory(row["id"])
            memory.last_accessed_at = datetime.now(UTC)
            output.append(MemorySearchResult(memory=memory, score=float(row["score"])))
        await self.db.flush()
        return output

    async def _search_python(
        self,
        *,
        query_vector: list[float],
        owner_id: uuid.UUID | None,
        workspace_ids: list[uuid.UUID] | None = None,
        memory_type: str | None,
        limit: int,
    ) -> list[MemorySearchResult]:
        conditions = [Memory.embedding.is_not(None)]
        scope = []
        if owner_id is not None:
            scope.append(Memory.owner_id == owner_id)
        if workspace_ids:
            scope.append(Memory.workspace_id.in_(workspace_ids))
        if scope:
            conditions.append(or_(*scope))
        if memory_type is not None:
            conditions.append(Memory.memory_type == memory_type)
        result = await self.db.execute(select(Memory).where(*conditions))
        scored = [
            MemorySearchResult(
                memory=memory, score=self._cosine(query_vector, memory.embedding or [])
            )
            for memory in result.scalars().all()
        ]
        for item in scored:
            item.memory.last_accessed_at = datetime.now(UTC)
        await self.db.flush()
        return sorted(scored, key=lambda item: item.score, reverse=True)[:limit]

    def _cosine(self, left: list[float], right: list[float]) -> float:
        dot = sum(a * b for a, b in zip(left, right, strict=False))
        left_norm = math.sqrt(sum(a * a for a in left))
        right_norm = math.sqrt(sum(b * b for b in right))
        if left_norm == 0 or right_norm == 0:
            return 0.0
        return dot / (left_norm * right_norm)

    @property
    def _is_postgres(self) -> bool:
        try:
            return self.db.sync_session.get_bind().dialect.name == "postgresql"
        except Exception:
            return False
