"""Memory pipeline — the end-to-end orchestrator for memory + RAG.

This is the single entry point the rest of the application (API routers,
agents) uses for intelligent memory. It composes the Phase 3 layers:

    extraction → evolution (dedup/contradiction/merge) → embedding → storage
    retrieval → ranking (similarity + importance + recency) → fusion → prompt

Write path::

    result = await MemoryPipeline(db).process_interaction(
        user_message=..., assistant_response=..., user_id=...,
    )

Read (RAG) path::

    prompt = await MemoryPipeline(db).prepare_prompt(query, user_id)

The pipeline owns no business rules itself — every rule lives in the layer
responsible for it — which keeps each stage independently testable.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.memory.evolution import EvolutionAction, EvolutionResult, MemoryEvolutionEngine
from app.memory.extraction import ExtractedMemory, ExtractedMemoryType, MemoryExtractor
from app.memory.fusion import MemoryContextBuilder
from app.memory.persistent import PersistentMemoryService
from app.memory.ranking import MemoryRanker, RankedMemory
from app.memory.retrieval_fusion import MemoryRetrievalFusionService, MemoryRetrievalResult
from app.models.rag import Memory
from app.rag.embeddings.service import EmbeddingService

logger = get_logger(__name__)


@dataclass
class InteractionResult:
    """Outcome of processing one conversation turn through the write path."""

    created: list[Memory] = field(default_factory=list)
    updated: list[Memory] = field(default_factory=list)
    merged: list[Memory] = field(default_factory=list)
    skipped: list[Memory] = field(default_factory=list)
    pruned_count: int = 0

    @property
    def stored_count(self) -> int:
        return len(self.created) + len(self.updated) + len(self.merged)


class MemoryPipeline:
    """Composes extraction, evolution, retrieval, ranking, and fusion."""

    def __init__(
        self,
        db: AsyncSession,
        embedding_service: EmbeddingService | None = None,
        llm_caller: Callable[[str], Coroutine[Any, Any, str]] | None = None,
    ) -> None:
        settings = get_settings()
        self.db = db
        self.embedding_service = embedding_service or EmbeddingService()
        self.memory_service = PersistentMemoryService(db, self.embedding_service)
        self.extractor = MemoryExtractor(capture_interactions=settings.memory_capture_interactions)
        self.ranker = MemoryRanker()
        self.context_builder = MemoryContextBuilder()
        self.evolution = MemoryEvolutionEngine(self.memory_service)
        self.llm_caller = llm_caller

    # ------------------------------------------------------------- write path

    def extract(
        self, user_message: str, assistant_response: str | None = None
    ) -> list[ExtractedMemory]:
        """Extraction only — no storage. Backs `POST /memory/extract`."""
        return self.extractor.extract(user_message, assistant_response)

    async def process_interaction(
        self,
        user_message: str,
        assistant_response: str | None,
        user_id: uuid.UUID | None,
    ) -> InteractionResult:
        """Full write path: hybrid extract → filter → embed (batch) → evolve → store."""
        settings = get_settings()
        result = InteractionResult()

        # Rule-based candidates
        rule_candidates = self.extract(user_message, assistant_response)

        # LLM-based candidates
        llm_candidates = []
        if self.llm_caller is not None:
            llm_candidates = await self.extractor.extract_with_llm(
                user_message, assistant_response, self.llm_caller
            )

        all_candidates = rule_candidates + llm_candidates

        # Deduplicate candidate batch before evolutionary reconciliation
        unique_candidates = []
        for cand in all_candidates:
            tokens = set(re.findall(r"[a-z0-9]+", cand.content.lower()))
            is_dup = False
            for existing in unique_candidates:
                exist_tokens = set(re.findall(r"[a-z0-9]+", existing.content.lower()))
                overlap = len(tokens & exist_tokens) / max(len(tokens | exist_tokens), 1)
                if overlap >= 0.8:
                    if cand.importance_score > existing.importance_score:
                        existing.importance_score = cand.importance_score
                    is_dup = True
                    break
            if not is_dup:
                unique_candidates.append(cand)

        candidates = [
            candidate
            for candidate in unique_candidates
            if candidate.importance_score >= settings.memory_extraction_min_importance
        ]

        if candidates:
            # Batch-embed all candidate contents up front so the per-candidate
            # searches and inserts below are cache hits, not one call each.
            await self.embedding_service.embed_memories([c.content for c in candidates])

        for candidate in candidates:
            evolution = await self.evolution.reconcile(candidate, user_id)
            self._record(result, evolution)

        if settings.memory_decay_enabled:
            result.pruned_count = await self.evolution.prune_stale(user_id)

        logger.info(
            "memory_pipeline_processed",
            user_id=str(user_id),
            candidates=len(candidates),
            created=len(result.created),
            updated=len(result.updated),
            merged=len(result.merged),
            skipped=len(result.skipped),
            pruned=result.pruned_count,
        )
        return result

    async def store_memory(
        self,
        *,
        content: str,
        memory_type: str = "fact",
        importance: float = 0.5,
        tags: list[str] | None = None,
        user_id: uuid.UUID | None = None,
    ) -> EvolutionResult:
        """Store one explicit memory, still guarded by evolution (no duplicates)."""
        try:
            extracted_type = ExtractedMemoryType(memory_type)
        except ValueError:
            extracted_type = ExtractedMemoryType.FACT
        candidate = ExtractedMemory(
            content=content.strip(),
            memory_type=extracted_type,
            importance_score=importance,
            slot=None,
            exclusive=False,
            tags=tags or [],
            occurred_at=datetime.now(UTC),
            meta={"source": "api", "extraction_method": "manual"},
        )
        return await self.evolution.reconcile(candidate, user_id)

    # -------------------------------------------------------------- read path

    async def get_relevant_memories(
        self,
        query: str,
        user_id: uuid.UUID | None,
        top_k: int | None = None,
    ) -> list[RankedMemory]:
        """Retrieve + rank: vector search, composite scoring, filtering, dedup."""
        settings = get_settings()
        limit = top_k or settings.memory_retrieval_top_k
        # Over-fetch so ranking has room to reorder and dedup before cutting to
        # top_k — pure similarity order is not the final order.
        raw_results = await self.memory_service.search_memories(
            query=query,
            owner_id=user_id,
            top_k=limit * 3,
            score_threshold=0.0,
        )
        return self.ranker.rank(raw_results, top_k=limit)

    def build_memory_context(self, user_query: str, memories: list[RankedMemory]) -> str:
        """Fuse ranked memories into the structured, budget-bounded block."""
        return self.context_builder.build_memory_context(user_query, memories)

    async def prepare_prompt(
        self,
        query: str,
        user_id: uuid.UUID | None,
        top_k: int | None = None,
    ) -> str:
        """Full read path: retrieve → rank → fuse → inject. Returns the prompt."""
        memories = await self.get_relevant_memories(query, user_id, top_k)
        context = self.build_memory_context(query, memories)
        return self.context_builder.inject_into_prompt(query, context)

    async def retrieve_and_fuse(
        self,
        query: str,
        user_id: uuid.UUID | None,
        *,
        memory_top_k: int = 10,
        chunk_top_k: int = 5,
        history: list[dict[str, str]] | None = None,
        workspace_ids: list[uuid.UUID] | None = None,
    ) -> MemoryRetrievalResult:
        """Hybrid read path: hybrid retrieval → rank → chunk retrieval → fuse.

        Uses :class:`MemoryRetrievalFusionService` for cross-source retrieval
        (memories + document chunks) with hybrid vector + keyword scoring.
        ``workspace_ids`` additionally pulls in team memories shared with the
        user's workspaces.
        """
        service = MemoryRetrievalFusionService(self.db, self.embedding_service, self.llm_caller)
        return await service.retrieve_and_fuse(
            query=query,
            user_id=user_id,
            memory_top_k=memory_top_k,
            chunk_top_k=chunk_top_k,
            history=history,
            workspace_ids=workspace_ids,
        )

    async def prepare_prompt_hybrid(
        self,
        query: str,
        user_id: uuid.UUID | None,
        *,
        memory_top_k: int = 10,
        chunk_top_k: int = 5,
        history: list[dict[str, str]] | None = None,
    ) -> str:
        """Full read path with hybrid retrieval + cross-source fusion."""
        result = await self.retrieve_and_fuse(
            query=query,
            user_id=user_id,
            memory_top_k=memory_top_k,
            chunk_top_k=chunk_top_k,
            history=history,
        )
        if not result.context:
            return query
        return self.context_builder.inject_into_prompt(query, result.context)

    # ----------------------------------------------------------------- helpers

    def _record(self, result: InteractionResult, evolution: EvolutionResult) -> None:
        match evolution.action:
            case EvolutionAction.CREATED:
                result.created.append(evolution.memory)
            case EvolutionAction.UPDATED:
                result.updated.append(evolution.memory)
            case EvolutionAction.MERGED:
                result.merged.append(evolution.memory)
            case EvolutionAction.SKIPPED:
                result.skipped.append(evolution.memory)
