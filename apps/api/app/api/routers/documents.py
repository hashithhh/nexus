"""Document ingestion and retrieval endpoints."""

from __future__ import annotations

import json
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser
from app.core.exceptions import ValidationError
from app.db.session import get_db
from app.models.rag import Chunk, Document
from app.models.user import User
from app.rag.retrieval.service import RetrievalService
from app.schemas.common import Message
from app.schemas.documents import (
    DocumentListItem,
    DocumentListResponse,
    DocumentRead,
    DocumentSearchRequest,
    DocumentSearchResponse,
    DocumentSearchResult,
    DocumentUploadResponse,
)

router = APIRouter(prefix="/documents", tags=["documents"])


@router.post(
    "/upload",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    file: Annotated[UploadFile, File()],
    metadata: Annotated[str | None, Form()] = None,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> DocumentUploadResponse:
    """Ingest an uploaded PDF, text, or Markdown document into pgvector."""
    parsed_metadata = _parse_metadata(metadata)
    content = await file.read()
    if not content:
        raise ValidationError("Uploaded document is empty")

    # Enrich metadata so list views can show size / page count without
    # re-reading the binary.
    parsed_metadata.setdefault("size", len(content))
    page_count = _pdf_page_count(content, file.content_type)
    if page_count is not None:
        parsed_metadata.setdefault("page_count", page_count)

    service = RetrievalService(db)
    document = await service.ingest_document(
        filename=file.filename or "document",
        content=content,
        content_type=file.content_type or "application/octet-stream",
        owner_id=current_user.id,
        metadata=parsed_metadata,
    )
    await db.commit()
    document = await service.get_document(document.id)
    return DocumentUploadResponse(
        document=DocumentRead.model_validate(document),
        chunk_count=len(document.chunks),
        embedding_model=service.embedding_service.model,
        embedding_dimension=service.embedding_service.dimension,
    )


@router.get("", response_model=DocumentListResponse)
async def list_documents(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> DocumentListResponse:
    """List the user's ingested documents (newest first, without chunk bodies)."""
    total = (
        await db.execute(
            select(func.count()).select_from(Document).where(Document.owner_id == current_user.id)
        )
    ).scalar_one()
    rows = (
        await db.execute(
            select(
                Document,
                func.count(Chunk.id).label("chunk_count"),
            )
            .outerjoin(Chunk, Chunk.document_id == Document.id)
            .where(Document.owner_id == current_user.id)
            .group_by(Document.id)
            .order_by(Document.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return DocumentListResponse(
        items=[
            DocumentListItem(
                id=document.id,
                filename=document.filename,
                content_type=document.content_type,
                checksum=document.checksum,
                doc_metadata=document.doc_metadata,
                text_preview=document.text_preview,
                created_at=document.created_at,
                updated_at=document.updated_at,
                chunk_count=chunk_count,
            )
            for document, chunk_count in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("/search", response_model=DocumentSearchResponse)
async def search_documents(
    payload: DocumentSearchRequest,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> DocumentSearchResponse:
    """Search the caller's document chunks by semantic similarity."""
    service = RetrievalService(db)
    results = await service.search_documents(
        query=payload.query,
        limit=payload.limit,
        metadata_filter=payload.metadata_filter,
        owner_id=current_user.id,
    )
    return DocumentSearchResponse(
        query=payload.query,
        results=[DocumentSearchResult(**result.__dict__) for result in results],
    )


@router.get("/{document_id}", response_model=DocumentRead)
async def get_document(
    document_id: uuid.UUID,
    _current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> DocumentRead:
    """Return one ingested document and its chunks."""
    document = await RetrievalService(db).get_document(document_id)
    return DocumentRead.model_validate(document)


@router.delete("/{document_id}", response_model=Message)
async def delete_document(
    document_id: uuid.UUID,
    _current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Message:
    """Delete a document and all associated chunks and embeddings."""
    await RetrievalService(db).delete_document(document_id)
    await db.commit()
    return Message(message="Document deleted")


def _pdf_page_count(content: bytes, content_type: str | None) -> int | None:
    if not content_type or "pdf" not in content_type.lower():
        return None
    try:
        from io import BytesIO

        from pypdf import PdfReader

        return len(PdfReader(BytesIO(content)).pages)
    except Exception:  # pragma: no cover — malformed PDFs still ingest fine
        return None


def _parse_metadata(metadata: str | None) -> dict:
    if not metadata:
        return {}
    try:
        value = json.loads(metadata)
    except json.JSONDecodeError as e:
        raise ValidationError("Metadata must be valid JSON") from e
    if not isinstance(value, dict):
        raise ValidationError("Metadata must be a JSON object")
    return value
