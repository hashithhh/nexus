"""Admin data-retention/export schemas — Phase 9.

Backs the two compliance endpoints in `app/api/routers/admin.py`: a full
export of one user's data, and a report of what a hard-delete removed. Both
are admin-only and audit-logged (see `app/core/audit.py`).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import Field

from app.schemas.common import APIModel


class UserExportProfile(APIModel):
    id: uuid.UUID
    email: str
    full_name: str | None
    role: str
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None


class UserExportMessage(APIModel):
    id: uuid.UUID
    role: str
    content: str
    agent_name: str | None
    model_used: str | None
    created_at: datetime


class UserExportSession(APIModel):
    id: uuid.UUID
    title: str
    pinned: bool
    created_at: datetime
    updated_at: datetime
    messages: list[UserExportMessage]


class UserExportDocumentChunk(APIModel):
    index: int
    text: str


class UserExportDocument(APIModel):
    id: uuid.UUID
    filename: str
    content_type: str
    created_at: datetime
    chunks: list[UserExportDocumentChunk]


class ExportedJob(APIModel):
    id: uuid.UUID
    kind: str
    request_key: uuid.UUID
    state: str
    attempts: int
    created_at: datetime
    payload: dict[str, Any] | None


class ExportedTurn(APIModel):
    id: uuid.UUID
    state: str
    created_at: datetime
    calls: int
    tokens: int
    duration_ms: int | None


class ExportedEvidence(APIModel):
    """How much one retrieved passage supported one claim."""

    retrieval_id: uuid.UUID
    rank: int
    causal_score: float
    necessity: float
    sufficiency: float


class ExportedClaim(APIModel):
    claim_index: int
    text: str
    support_score: float
    supported: bool
    evidence: list[ExportedEvidence]


class ExportedRetrieval(APIModel):
    """A passage snapshot. Kept even after its source document is deleted."""

    id: uuid.UUID
    rank: int
    source: str
    document_id: uuid.UUID | None
    document_title: str | None
    content: str


class ExportedAttributionRun(APIModel):
    """One evidence measurement: the question, the answer and what supported it."""

    id: uuid.UUID
    message_id: uuid.UUID
    query: str
    answer: str
    status: str
    error: str | None
    created_at: datetime
    completed_at: datetime | None
    retrievals: list[ExportedRetrieval]
    claims: list[ExportedClaim]


class UserExportResponse(APIModel):
    """A user's complete data, gathered for a data-subject access request."""

    archived_memories: list[dict[str, Any]] = Field(default_factory=list)
    jobs: list[ExportedJob] = Field(default_factory=list)
    activity: list[ExportedTurn] = Field(default_factory=list)
    exported_at: datetime
    user: UserExportProfile
    sessions: list[UserExportSession] = Field(default_factory=list)
    documents: list[UserExportDocument] = Field(default_factory=list)
    # Attribution stores its own copies of questions, answers and passage
    # text, which outlive the chat and the documents they came from.
    attribution: list[ExportedAttributionRun] = Field(default_factory=list)


class UserHardDeleteResponse(APIModel):
    """Report of what a hard-delete permanently removed."""

    message: str
    deleted: dict[str, int]
