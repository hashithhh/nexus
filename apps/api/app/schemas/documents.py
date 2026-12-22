"""Document RAG API schemas."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import ConfigDict, Field, field_serializer

from app.schemas.common import APIModel


class ChunkRead(APIModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    chunk_index: int
    text: str
    token_count: int
    start_char: int
    end_char: int
    chunk_metadata: dict[str, Any]


class DocumentRead(APIModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    content_type: str
    checksum: str
    doc_metadata: dict[str, Any]
    text_preview: str | None
    created_at: datetime
    updated_at: datetime
    chunks: list[ChunkRead] = Field(default_factory=list)


class DocumentUploadResponse(APIModel):
    document: DocumentRead
    chunk_count: int
    embedding_model: str
    embedding_dimension: int


class DocumentListItem(APIModel):
    """Lightweight document row for list views (no chunk bodies)."""

    id: uuid.UUID
    filename: str
    content_type: str
    checksum: str
    doc_metadata: dict[str, Any]
    text_preview: str | None
    created_at: datetime
    updated_at: datetime
    chunk_count: int

    @field_serializer("created_at", "updated_at")
    def _serialize_utc(self, value: datetime) -> str:
        # Naive datetimes from SQLite are UTC — pin them so browsers
        # don't parse the ISO string as local time.
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.isoformat()


class DocumentListResponse(APIModel):
    items: list[DocumentListItem]
    total: int
    limit: int
    offset: int


class DocumentSearchRequest(APIModel):
    query: str = Field(min_length=1, max_length=4000)
    limit: int = Field(default=5, ge=1, le=50)
    metadata_filter: dict[str, Any] | None = None


class DocumentSearchResult(APIModel):
    document_id: uuid.UUID
    chunk_id: uuid.UUID
    filename: str
    text: str
    score: float
    metadata: dict[str, Any]


class DocumentSearchResponse(APIModel):
    query: str
    results: list[DocumentSearchResult]
