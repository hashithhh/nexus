"""Admin data-retention/export schemas — Phase 9.

Backs the two compliance endpoints in `app/api/routers/admin.py`: a full
export of one user's data, and a report of what a hard-delete removed. Both
are admin-only and audit-logged (see `app/core/audit.py`).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class UserExportProfile(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str | None
    role: str
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None


class UserExportMessage(BaseModel):
    id: uuid.UUID
    role: str
    content: str
    agent_name: str | None
    model_used: str | None
    created_at: datetime


class UserExportSession(BaseModel):
    id: uuid.UUID
    title: str
    pinned: bool
    created_at: datetime
    updated_at: datetime
    messages: list[UserExportMessage]


class UserExportMemory(BaseModel):
    id: uuid.UUID
    memory_type: str
    content: str
    memory_metadata: dict[str, Any]
    created_at: datetime


class UserExportDocumentChunk(BaseModel):
    index: int
    text: str


class UserExportDocument(BaseModel):
    id: uuid.UUID
    filename: str
    content_type: str
    created_at: datetime
    chunks: list[UserExportDocumentChunk]


class UserExportResponse(BaseModel):
    """A user's complete data, gathered for a data-subject access request."""

    exported_at: datetime
    user: UserExportProfile
    sessions: list[UserExportSession] = Field(default_factory=list)
    memories: list[UserExportMemory] = Field(default_factory=list)
    documents: list[UserExportDocument] = Field(default_factory=list)


class UserHardDeleteResponse(BaseModel):
    """Report of what a hard-delete permanently removed."""

    message: str
    deleted: dict[str, int]
