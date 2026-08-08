"""Persistent memory API schemas."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer

# Legacy taxonomy (Milestone 1/2) + extraction taxonomy (Milestone 3).
MemoryTypeLiteral = Literal[
    "episodic", "semantic", "procedural", "fact", "preference", "summary", "interaction"
]


class MemoryCreate(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    memory_type: MemoryTypeLiteral = "semantic"
    importance: float = Field(default=0.5, ge=0.0, le=1.0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class MemoryUpdate(BaseModel):
    content: str | None = Field(default=None, min_length=1, max_length=4000)
    memory_type: MemoryTypeLiteral | None = None
    importance: float | None = Field(default=None, ge=0.0, le=1.0)
    metadata: dict[str, Any] | None = None
    # Phase 5 sharing: workspace id to share, explicit null to unshare;
    # "not provided" detected via model_fields_set.
    workspace_id: uuid.UUID | None = None


class MemoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID | None
    workspace_id: uuid.UUID | None = None
    memory_type: str
    content: str
    memory_metadata: dict[str, Any]
    embedding_model: str | None
    embedding_dimension: int | None
    last_accessed_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @field_serializer("last_accessed_at", "created_at", "updated_at")
    def _pin_utc(self, value: datetime | None) -> datetime | None:
        # SQLite returns naive datetimes; without tzinfo the browser parses
        # them as local time and timestamps drift by the UTC offset.
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value


class MemoryListResponse(BaseModel):
    items: list[MemoryRead]
    total: int
    limit: int
    offset: int


class MemorySearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=5, ge=1, le=50)
    score_threshold: float = Field(default=0.15, ge=-1.0, le=1.0)
    memory_type: MemoryTypeLiteral | None = None


class MemorySearchResult(BaseModel):
    memory: MemoryRead
    score: float


class MemorySearchResponse(BaseModel):
    query: str
    results: list[MemorySearchResult]
