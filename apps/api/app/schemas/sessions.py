"""Chat session API schemas.

The message payload intentionally uses the frontend's camelCase field
names (agentName, modelUsed, toolCalls, createdAt-in-milliseconds) — the
web client persists messages verbatim, so the wire format matches its
StoredMessage type exactly.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import ConfigDict, Field, field_serializer

from app.schemas.common import APIModel


class SessionMessage(APIModel):
    """One conversation turn, in the web client's storage shape."""

    id: uuid.UUID
    role: Literal["user", "assistant"]
    content: str = Field(max_length=200_000)
    agentName: str | None = Field(default=None, max_length=128)
    modelUsed: str | None = Field(default=None, max_length=128)
    error: bool = False
    flagged: bool = False
    flaggedCategories: list[str] | None = None
    interrupted: bool = False
    sources: list[dict[str, Any]] | None = None
    toolCalls: list[dict[str, Any]] | None = None
    reasoning: str | None = Field(default=None, max_length=100_000)
    # Phase 6: the server's id for an assistant turn, echoed back by the
    # client. Distinct from `id`, which the client generates offline — only
    # this one addresses the attribution API, so it has to survive the
    # round-trip or attribution is unreachable on reloaded history.
    serverMessageId: uuid.UUID | None = None
    createdAt: int = Field(
        ge=0, le=253402300799999, description="Client creation time, epoch milliseconds"
    )


class SessionCreate(APIModel):
    id: uuid.UUID | None = Field(
        default=None, description="Client-generated id (kept for offline-first sync)"
    )
    title: str = Field(default="New chat", min_length=1, max_length=256)
    pinned: bool = False


class SessionUpdate(APIModel):
    title: str | None = Field(default=None, min_length=1, max_length=256)
    pinned: bool | None = None


class SessionRead(APIModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    pinned: bool
    workspace_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime

    @field_serializer("created_at", "updated_at")
    def _serialize_utc(self, value: datetime) -> str:
        # SQLite hands back naive datetimes; the stored value is UTC, so
        # pin it — otherwise browsers parse the ISO string as local time
        # and sync's latest-wins comparison skews by the UTC offset.
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.isoformat()


class SessionDetail(SessionRead):
    messages: list[SessionMessage] = Field(default_factory=list)


class SessionExport(APIModel):
    """`GET /sessions/{id}/export?format=json` body."""

    id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime
    messages: list[SessionMessage]


class SessionListResponse(APIModel):
    items: list[SessionRead]
    total: int
    limit: int
    offset: int


class MessageListResponse(APIModel):
    items: list[SessionMessage]
    total: int
    limit: int
    offset: int


class MessagesReplace(APIModel):
    """Bulk replace — the client owns message history and pushes it whole."""

    messages: list[SessionMessage] = Field(max_length=500)
