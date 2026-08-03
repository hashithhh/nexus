"""Memory pipeline endpoints (Phase 3 final API).

Thin HTTP layer over `MemoryPipeline` — routes validate input, delegate to the
service layer, and shape the response. No business logic lives here.

* `POST /memory/extract`  — extraction only (nothing stored).
* `POST /memory/store`    — store one memory, evolution-guarded (no duplicates).
* `GET  /memory/retrieve` — ranked semantic retrieval + fused LLM-ready context.
* `POST /memory/process`  — the full write pipeline for one conversation turn.

The lower-level `/memories` CRUD router remains for direct record management.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser
from app.db.session import get_db
from app.memory.pipeline import MemoryPipeline
from app.models.user import User
from app.schemas.memories import (
    ExtractedMemoryRead,
    MemoryExtractRequest,
    MemoryExtractResponse,
    MemoryProcessRequest,
    MemoryProcessResponse,
    MemoryRead,
    MemoryRetrieveResponse,
    MemoryStoreRequest,
    MemoryStoreResponse,
    RankedMemoryRead,
)

router = APIRouter(prefix="/memory", tags=["memory-pipeline"])


@router.post("/extract", response_model=MemoryExtractResponse)
async def extract_memories(
    payload: MemoryExtractRequest,
    _current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> MemoryExtractResponse:
    """Extract structured memory candidates from a conversation turn (no storage)."""
    candidates = MemoryPipeline(db).extract(payload.user_message, payload.assistant_response)
    return MemoryExtractResponse(
        memories=[
            ExtractedMemoryRead(
                content=candidate.content,
                memory_type=candidate.memory_type.value,
                importance_score=candidate.importance_score,
                slot=candidate.slot,
                tags=candidate.tags,
                occurred_at=candidate.occurred_at,
            )
            for candidate in candidates
        ],
        count=len(candidates),
    )


@router.post("/store", response_model=MemoryStoreResponse, status_code=status.HTTP_201_CREATED)
async def store_memory(
    payload: MemoryStoreRequest,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> MemoryStoreResponse:
    """Store one memory with embedding, deduplicated by the evolution engine."""
    result = await MemoryPipeline(db).store_memory(
        content=payload.content,
        memory_type=payload.memory_type,
        importance=payload.importance,
        tags=payload.tags,
        user_id=current_user.id,
    )
    await db.commit()
    return MemoryStoreResponse(
        action=result.action.value,
        memory=MemoryRead.model_validate(result.memory),
    )


@router.get("/retrieve", response_model=MemoryRetrieveResponse)
async def retrieve_memories(
    query: str = Query(min_length=1, max_length=4000),
    top_k: int = Query(default=5, ge=1, le=50),
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> MemoryRetrieveResponse:
    """Retrieve ranked relevant memories and the fused LLM-ready context block."""
    pipeline = MemoryPipeline(db)
    ranked = await pipeline.get_relevant_memories(query, current_user.id, top_k)
    context = pipeline.build_memory_context(query, ranked)
    await db.commit()  # persists last_accessed_at touches
    return MemoryRetrieveResponse(
        query=query,
        results=[
            RankedMemoryRead(
                memory=MemoryRead.model_validate(item.memory),
                similarity=item.similarity,
                importance=item.importance,
                recency=item.recency,
                score=item.score,
            )
            for item in ranked
        ],
        context=context,
    )


@router.post("/process", response_model=MemoryProcessResponse)
async def process_interaction(
    payload: MemoryProcessRequest,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> MemoryProcessResponse:
    """Run the full pipeline: extract → filter → embed → evolve → store."""
    result = await MemoryPipeline(db).process_interaction(
        user_message=payload.user_message,
        assistant_response=payload.assistant_response,
        user_id=current_user.id,
    )
    await db.commit()
    return MemoryProcessResponse(
        created=[MemoryRead.model_validate(m) for m in result.created],
        updated=[MemoryRead.model_validate(m) for m in result.updated],
        merged=[MemoryRead.model_validate(m) for m in result.merged],
        skipped_count=len(result.skipped),
        pruned_count=result.pruned_count,
    )
