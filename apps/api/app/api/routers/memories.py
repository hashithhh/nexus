"""Persistent memory endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, require_share_rights
from app.api.routers.collab import manager
from app.db.session import get_db
from app.memory.persistent import PersistentMemoryService
from app.models.user import User
from app.schemas.common import Message
from app.schemas.memories import (
    MemoryCreate,
    MemoryListResponse,
    MemoryRead,
    MemorySearchRequest,
    MemorySearchResponse,
    MemorySearchResult,
    MemoryUpdate,
)

router = APIRouter(prefix="/memories", tags=["memories"])


@router.post("", response_model=MemoryRead, status_code=status.HTTP_201_CREATED)
async def create_memory(
    payload: MemoryCreate,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> MemoryRead:
    """Create a durable semantic, episodic, or procedural memory."""
    memory = await PersistentMemoryService(db).create_memory(
        content=payload.content,
        memory_type=payload.memory_type,
        owner_id=current_user.id,
        metadata=payload.metadata,
        importance=payload.importance,
    )
    await db.commit()
    return MemoryRead.model_validate(memory)


@router.get("", response_model=MemoryListResponse)
async def list_memories(
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
    memory_type: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> MemoryListResponse:
    """List the current user's memories with pagination."""
    memories, total = await PersistentMemoryService(db).list_memories(
        owner_id=current_user.id,
        memory_type=memory_type,
        limit=limit,
        offset=offset,
    )
    return MemoryListResponse(
        items=[MemoryRead.model_validate(memory) for memory in memories],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{memory_id}", response_model=MemoryRead)
async def get_memory(
    memory_id: uuid.UUID,
    _current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> MemoryRead:
    """Fetch one memory by id."""
    memory = await PersistentMemoryService(db).get_memory(memory_id, owner_id=_current_user.id)
    return MemoryRead.model_validate(memory)


@router.patch("/{memory_id}", response_model=MemoryRead)
async def update_memory(
    memory_id: uuid.UUID,
    payload: MemoryUpdate,
    _current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> MemoryRead:
    """Update memory content, type, metadata, importance, or sharing."""
    owned = await PersistentMemoryService(db).get_memory(memory_id, owner_id=_current_user.id)
    share_target: uuid.UUID | None = None
    if "workspace_id" in payload.model_fields_set:
        if payload.workspace_id is not None:
            await require_share_rights(db, _current_user, payload.workspace_id)
            share_target = payload.workspace_id
        owned.workspace_id = payload.workspace_id
    memory = await PersistentMemoryService(db).update_memory(
        memory_id,
        content=payload.content,
        memory_type=payload.memory_type,
        metadata=payload.metadata,
        importance=payload.importance,
    )
    await db.commit()
    if share_target is not None:
        # Notify the workspace so members refresh their team-memory view live.
        await manager.broadcast(
            share_target,
            "memory_shared",
            {"memoryId": str(memory.id)},
            user={"id": str(_current_user.id), "email": _current_user.email},
        )
    return MemoryRead.model_validate(memory)


@router.post("/search", response_model=MemorySearchResponse)
async def search_memories(
    payload: MemorySearchRequest,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> MemorySearchResponse:
    """Search current user's memories by vector similarity."""
    results = await PersistentMemoryService(db).search_memories(
        query=payload.query,
        owner_id=current_user.id,
        memory_type=payload.memory_type,
        top_k=payload.top_k,
        score_threshold=payload.score_threshold,
    )
    await db.commit()
    return MemorySearchResponse(
        query=payload.query,
        results=[
            MemorySearchResult(memory=MemoryRead.model_validate(result.memory), score=result.score)
            for result in results
        ],
    )


@router.delete("/{memory_id}", response_model=Message)
async def delete_memory(
    memory_id: uuid.UUID,
    _current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Message:
    """Delete one memory by id."""
    await PersistentMemoryService(db).delete_memory(memory_id, owner_id=_current_user.id)
    await db.commit()
    return Message(message="Memory deleted")
