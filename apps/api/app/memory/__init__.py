"""Memory subsystem — Phase 3.

Two complementary surfaces:

* **Durable memory + RAG pipeline** (Milestones 2-3): `MemoryPipeline` is the
  entry point — extraction, evolution (dedup/contradiction/merge/decay),
  pgvector-backed retrieval, composite ranking, and LLM context fusion, all on
  PostgreSQL via `PersistentMemoryService`.

* **In-process typed memory** (Milestone 1): `MemoryService` with the
  episodic / semantic / procedural record taxonomy over a pluggable store.

Typical usage::

    from app.memory import MemoryPipeline

    pipeline = MemoryPipeline(db)
    await pipeline.process_interaction(user_message, assistant_response, user_id)
    prompt = await pipeline.prepare_prompt(query, user_id)
"""

from __future__ import annotations

from app.memory.base import BaseMemory
from app.memory.episodic import EpisodicMemory
from app.memory.evolution import EvolutionAction, EvolutionResult, MemoryEvolutionEngine
from app.memory.extraction import ExtractedMemory, ExtractedMemoryType, MemoryExtractor
from app.memory.fusion import MemoryContextBuilder
from app.memory.persistent import MemorySearchResult, PersistentMemoryService
from app.memory.pipeline import InteractionResult, MemoryPipeline
from app.memory.procedural import ProceduralMemory
from app.memory.ranking import MemoryRanker, RankedMemory
from app.memory.retrieval_fusion import (
    CrossSourceContextFusion,
    DocumentChunkRetriever,
    HybridMemoryRetrieval,
    MemoryRetrievalFusionService,
    MemoryRetrievalResult,
    UnifiedSearchResult,
)
from app.memory.semantic import SemanticMemory
from app.memory.service import MemoryService
from app.memory.store import InMemoryStore, MemoryStore
from app.memory.types import (
    EpisodicRecord,
    MemoryRecord,
    MemoryRecordUnion,
    MemoryType,
    ProceduralRecord,
    SemanticRecord,
)

__all__ = [
    "BaseMemory",
    "CrossSourceContextFusion",
    "DocumentChunkRetriever",
    "EpisodicMemory",
    "EpisodicRecord",
    "EvolutionAction",
    "EvolutionResult",
    "ExtractedMemory",
    "ExtractedMemoryType",
    "HybridMemoryRetrieval",
    "InMemoryStore",
    "InteractionResult",
    "MemoryContextBuilder",
    "MemoryEvolutionEngine",
    "MemoryExtractor",
    "MemoryPipeline",
    "MemoryRanker",
    "MemoryRecord",
    "MemoryRecordUnion",
    "MemoryRetrievalFusionService",
    "MemoryRetrievalResult",
    "MemorySearchResult",
    "MemoryService",
    "MemoryStore",
    "MemoryType",
    "PersistentMemoryService",
    "ProceduralMemory",
    "ProceduralRecord",
    "RankedMemory",
    "SemanticMemory",
    "SemanticRecord",
    "UnifiedSearchResult",
]
