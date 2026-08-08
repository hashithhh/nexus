"""Admin data-retention/export endpoints — Phase 9.

Two compliance operations, both admin-only and audit-logged in the same
transaction as the change they record (see `app/core/audit.py`):

* `GET /admin/users/{user_id}/export`  — a full data-subject access request:
  everything the platform holds about one user, gathered into one payload.
* `DELETE /admin/users/{user_id}`      — hard deletion. Unlike the soft
  deletes used elsewhere (`Workspace.deleted_at`, `ChatSession.deleted_at`),
  this actually removes rows: chat history, memories, documents (and their
  chunks/embeddings), and workspace memberships, then the user row itself.
  Rows are deleted explicitly by owner/user id rather than relying on the
  database's `ON DELETE` behaviour — the same reasoning `test_audit.py`
  documents for why `AuditLog.actor_email` is denormalised: SQLite (used in
  this suite) does not enforce `FOREIGN KEY` cascades, so a hard-delete
  endpoint that depended on them would pass in CI and leave orphaned rows in
  SQLite deployments. Explicit deletes are correct on both engines.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import RequireAdmin
from app.core.audit import record as audit_record
from app.core.exceptions import NotFoundError, ValidationError
from app.db.session import get_db
from app.models.chat import ChatMessage, ChatSession
from app.models.rag import Chunk, Document, Embedding, Memory
from app.models.user import User
from app.models.workspace import WorkspaceMember
from app.schemas.admin import (
    UserExportDocument,
    UserExportDocumentChunk,
    UserExportMemory,
    UserExportMessage,
    UserExportProfile,
    UserExportResponse,
    UserExportSession,
    UserHardDeleteResponse,
)

router = APIRouter(prefix="/admin", tags=["admin"])


async def _exec_delete(db: AsyncSession, stmt: Any) -> int:
    """Run a DELETE and return the row count.

    `Result.rowcount` genuinely exists on the `CursorResult` a DELETE
    returns, but the async `Result[Any]` stub SQLAlchemy exposes doesn't
    type it — the same gap `app/memory/persistent.py` and
    `app/rag/retrieval/service.py` already carry as baseline mypy debt.
    Isolated here once rather than one `# type: ignore` per call site.
    """
    result = await db.execute(stmt)
    return result.rowcount or 0  # type: ignore[attr-defined]


@router.get("/users/{user_id}/export", response_model=UserExportResponse)
async def export_user_data(
    user_id: uuid.UUID,
    admin: User = RequireAdmin,
    db: AsyncSession = Depends(get_db),
) -> UserExportResponse:
    """Gather everything the platform holds about one user."""
    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError("User not found", user_id=str(user_id))

    sessions = (
        (
            await db.execute(
                select(ChatSession)
                .options(selectinload(ChatSession.messages))
                .where(ChatSession.owner_id == user_id)
                .order_by(ChatSession.created_at)
            )
        )
        .scalars()
        .all()
    )
    memories = (
        (
            await db.execute(
                select(Memory).where(Memory.owner_id == user_id).order_by(Memory.created_at)
            )
        )
        .scalars()
        .all()
    )
    documents = (
        (
            await db.execute(
                select(Document)
                .options(selectinload(Document.chunks))
                .where(Document.owner_id == user_id)
                .order_by(Document.created_at)
            )
        )
        .scalars()
        .all()
    )

    payload = UserExportResponse(
        exported_at=datetime.now(UTC),
        user=UserExportProfile(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=user.role.value,
            is_active=user.is_active,
            created_at=user.created_at,
            last_login_at=user.last_login_at,
        ),
        sessions=[
            UserExportSession(
                id=session.id,
                title=session.title,
                pinned=session.pinned,
                created_at=session.created_at,
                updated_at=session.updated_at,
                messages=[
                    UserExportMessage(
                        id=message.id,
                        role=message.role,
                        content=message.content,
                        agent_name=message.agent_name,
                        model_used=message.model_used,
                        created_at=message.created_at,
                    )
                    for message in session.messages
                ],
            )
            for session in sessions
        ],
        memories=[
            UserExportMemory(
                id=memory.id,
                memory_type=memory.memory_type,
                content=memory.content,
                memory_metadata=memory.memory_metadata,
                created_at=memory.created_at,
            )
            for memory in memories
        ],
        documents=[
            UserExportDocument(
                id=document.id,
                filename=document.filename,
                content_type=document.content_type,
                created_at=document.created_at,
                chunks=[
                    UserExportDocumentChunk(index=chunk.chunk_index, text=chunk.text)
                    for chunk in sorted(document.chunks, key=lambda c: c.chunk_index)
                ],
            )
            for document in documents
        ],
    )

    await audit_record(
        db,
        action="user.data.exported",
        resource_type="user",
        actor=admin,
        resource_id=user_id,
        detail={
            "exported_email": user.email,
            "sessions": len(sessions),
            "memories": len(memories),
            "documents": len(documents),
        },
    )
    await db.commit()
    return payload


@router.delete("/users/{user_id}", response_model=UserHardDeleteResponse)
async def hard_delete_user(
    user_id: uuid.UUID,
    admin: User = RequireAdmin,
    db: AsyncSession = Depends(get_db),
) -> UserHardDeleteResponse:
    """Permanently remove a user and everything they own.

    Irreversible. Excludes the caller's own account — an admin hard-deleting
    themselves via this endpoint is almost certainly a mistake, and there is
    no undo.
    """
    if user_id == admin.id:
        raise ValidationError("Cannot hard-delete your own account via this endpoint")

    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError("User not found", user_id=str(user_id))
    deleted_email = user.email

    session_ids = list(
        (await db.execute(select(ChatSession.id).where(ChatSession.owner_id == user_id))).scalars()
    )
    message_count = 0
    if session_ids:
        message_count = await _exec_delete(
            db, delete(ChatMessage).where(ChatMessage.session_id.in_(session_ids))
        )
    session_count = await _exec_delete(
        db, delete(ChatSession).where(ChatSession.owner_id == user_id)
    )

    memory_count = await _exec_delete(db, delete(Memory).where(Memory.owner_id == user_id))

    doc_ids = list(
        (await db.execute(select(Document.id).where(Document.owner_id == user_id))).scalars()
    )
    chunk_count = 0
    if doc_ids:
        chunk_ids = list(
            (await db.execute(select(Chunk.id).where(Chunk.document_id.in_(doc_ids)))).scalars()
        )
        if chunk_ids:
            await db.execute(delete(Embedding).where(Embedding.chunk_id.in_(chunk_ids)))
        chunk_count = await _exec_delete(db, delete(Chunk).where(Chunk.document_id.in_(doc_ids)))
    document_count = await _exec_delete(db, delete(Document).where(Document.owner_id == user_id))

    membership_count = await _exec_delete(
        db, delete(WorkspaceMember).where(WorkspaceMember.user_id == user_id)
    )

    deleted_counts = {
        "chat_messages": message_count,
        "chat_sessions": session_count,
        "memories": memory_count,
        "documents": document_count,
        "document_chunks": chunk_count,
        "workspace_memberships": membership_count,
    }

    # Recorded before the user row is deleted, so `deleted_email` is the only
    # place this specific user's address survives — AuditLog.actor_email
    # records the *admin* who acted, not the account that was removed.
    await audit_record(
        db,
        action="user.hard_deleted",
        resource_type="user",
        actor=admin,
        resource_id=user_id,
        detail={"deleted_email": deleted_email, **deleted_counts},
    )
    await db.execute(delete(User).where(User.id == user_id))
    await db.commit()

    return UserHardDeleteResponse(
        message="User and associated data permanently deleted",
        deleted=deleted_counts,
    )
