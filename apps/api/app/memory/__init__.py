"""Memory subsystem — durable memory over PostgreSQL.

`MemoryPipeline` is the entry point: extraction, evolution (dedup /
contradiction / merge / decay), pgvector-backed retrieval, composite ranking,
and LLM context fusion, all persisted through `PersistentMemoryService`.

Typical usage::

    from app.memory import MemoryPipeline

    pipeline = MemoryPipeline(db)
    await pipeline.process_interaction(user_message, assistant_response, user_id)
    prompt = await pipeline.prepare_prompt(query, user_id)

An in-process typed-memory taxonomy (episodic / semantic / procedural records
over a pluggable store) lived here until 2026-08-06. Nothing outside the
package ever imported it — the durable path above was always the one wired to
the agents and routers — so it was removed rather than maintained as a second
way to do the same thing. Recoverable from git history if it is ever wanted.
"""

from __future__ import annotations

from app.memory.evolution import EvolutionAction, EvolutionResult, MemoryEvolutionEngine
from app.memory.extraction import ExtractedMemory, ExtractedMemoryType, MemoryExtractor
from app.memory.fusion import MemoryContextBuilder
from app.memory.persistent import MemorySearchResult, PersistentMemoryService
from app.memory.pipeline import InteractionResult, MemoryPipeline
from app.memory.ranking import MemoryRanker, RankedMemory
from app.memory.retrieval_fusion import (
    CrossSourceContextFusion,
    DocumentChunkRetriever,
    HybridMemoryRetrieval,
    MemoryRetrievalFusionService,
    MemoryRetrievalResult,
    UnifiedSearchResult,
)

__all__ = [
    "CrossSourceContextFusion",
    "DocumentChunkRetriever",
    "EvolutionAction",
    "EvolutionResult",
    "ExtractedMemory",
    "ExtractedMemoryType",
    "HybridMemoryRetrieval",
    "InteractionResult",
    "MemoryContextBuilder",
    "MemoryEvolutionEngine",
    "MemoryExtractor",
    "MemoryPipeline",
    "MemoryRanker",
    "MemoryRetrievalFusionService",
    "MemoryRetrievalResult",
    "MemorySearchResult",
    "PersistentMemoryService",
    "RankedMemory",
    "UnifiedSearchResult",
]
