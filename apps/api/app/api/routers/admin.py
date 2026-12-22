"""Admin data-retention/export endpoints — Phase 9.

Two compliance operations, both admin-only and audit-logged in the same
transaction as the change they record (see `app/core/audit.py`):

* `GET /admin/users/{user_id}/export`  — a full data-subject access request:
  everything the platform holds about one user, gathered into one payload.
* `DELETE /admin/users/{user_id}`      — hard deletion. Unlike the soft
  deletes used elsewhere (`Workspace.deleted_at`, `ChatSession.deleted_at`),
  this actually removes rows: chat history, documents (and their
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
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import RequireAdmin
from app.core.audit import record as audit_record
from app.core.exceptions import NotFoundError, ValidationError
from app.core.logging import get_logger
from app.db.session import get_db
from app.models.attribution import (
    AttributionClaim,
    AttributionEdge,
    AttributionRetrieval,
    AttributionRun,
)
from app.models.chat import ChatMessage, ChatSession
from app.models.job import Job
from app.models.rag import Chunk, Document, Embedding
from app.models.usage import TurnUsage
from app.models.user import User
from app.models.workspace import WorkspaceMember
from app.rag.vector_backend import default_client, delete_vectors, lodestone_enabled
from app.schemas.admin import (
    ExportedAttributionRun,
    ExportedClaim,
    ExportedEvidence,
    ExportedJob,
    ExportedRetrieval,
    ExportedTurn,
    UserExportDocument,
    UserExportDocumentChunk,
    UserExportMessage,
    UserExportProfile,
    UserExportResponse,
    UserExportSession,
    UserHardDeleteResponse,
)

router = APIRouter(prefix="/admin", tags=["admin"])
logger = get_logger(__name__)


async def _has_archive(db: AsyncSession) -> bool:
    return db.get_bind().dialect.name == "postgresql" and bool(
        await db.scalar(text("SELECT to_regclass('legacy_memories') IS NOT NULL"))
    )


async def _exec_delete(db: AsyncSession, stmt: Any) -> int:
    """Run a DELETE and return the row count.

    `Result.rowcount` genuinely exists on the `CursorResult` a DELETE
    returns, but the async `Result[Any]` stub SQLAlchemy exposes doesn't
    type it — the same gap `app/rag/retrieval/service.py` handles.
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

    jobs = await db.scalars(select(Job).where(Job.owner_id == user_id).order_by(Job.created_at))
    activity = await db.scalars(
        select(TurnUsage).where(TurnUsage.owner_id == user_id).order_by(TurnUsage.created_at)
    )
    runs = (
        await db.scalars(
            select(AttributionRun)
            .options(
                selectinload(AttributionRun.retrievals),
                selectinload(AttributionRun.claims).selectinload(AttributionClaim.edges),
            )
            .where(AttributionRun.user_id == user_id)
            .order_by(AttributionRun.created_at)
        )
    ).all()
    attribution = [
        ExportedAttributionRun(
            id=run.id,
            message_id=run.message_id,
            query=run.query,
            answer=run.answer,
            status=run.status,
            error=run.error,
            created_at=run.created_at,
            completed_at=run.completed_at,
            retrievals=[
                ExportedRetrieval.model_validate(r, from_attributes=True)
                for r in sorted(run.retrievals, key=lambda r: r.rank)
            ],
            claims=[
                ExportedClaim(
                    claim_index=claim.claim_index,
                    text=claim.text,
                    support_score=claim.support_score,
                    supported=claim.supported,
                    evidence=[
                        ExportedEvidence.model_validate(edge, from_attributes=True)
                        for edge in sorted(claim.edges, key=lambda e: e.rank)
                    ],
                )
                for claim in sorted(run.claims, key=lambda c: c.claim_index)
            ],
        )
        for run in runs
    ]
    archived = []
    if await _has_archive(db):
        archived = list(
            await db.scalars(
                text(
                    "SELECT to_jsonb(m) FROM legacy_memories m WHERE owner_id = :owner ORDER BY created_at, id"
                ),
                {"owner": user_id},
            )
        )
    payload = UserExportResponse(
        attribution=attribution,
        archived_memories=archived,
        jobs=[ExportedJob.model_validate(j, from_attributes=True) for j in jobs],
        activity=[ExportedTurn.model_validate(t, from_attributes=True) for t in activity],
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
            "documents": len(documents),
            "attribution_runs": len(attribution),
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
    # Collected before the rows go: afterwards nothing maps this account to
    # its Lodestone vectors, and Lodestone cannot list keys to find orphans.
    vector_keys: list[int] = []
    if lodestone_enabled():
        vector_keys = [
            key
            for key in (
                await db.execute(
                    select(Embedding.vector_key)
                    .join(Chunk, Chunk.id == Embedding.chunk_id)
                    .join(Document, Document.id == Chunk.document_id)
                    .where(Document.owner_id == user_id, Embedding.vector_key.is_not(None))
                )
            ).scalars()
            if key is not None
        ]
    # Captures retain full answer text and excerpts, even after document deletion.
    await db.execute(delete(Job).where(Job.owner_id == user_id))
    await db.execute(delete(TurnUsage).where(TurnUsage.owner_id == user_id))
    runs = select(AttributionRun.id).where(AttributionRun.user_id == user_id)
    claims = select(AttributionClaim.id).where(AttributionClaim.run_id.in_(runs))
    await db.execute(delete(AttributionEdge).where(AttributionEdge.claim_id.in_(claims)))
    await db.execute(delete(AttributionClaim).where(AttributionClaim.run_id.in_(runs)))
    await db.execute(delete(AttributionRetrieval).where(AttributionRetrieval.run_id.in_(runs)))
    await db.execute(delete(AttributionRun).where(AttributionRun.user_id == user_id))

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
    if await _has_archive(db):
        await db.execute(
            text("DELETE FROM legacy_memories WHERE owner_id = :owner"), {"owner": user_id}
        )
    await db.execute(delete(User).where(User.id == user_id))
    await db.commit()

    # After the commit, so a rollback cannot leave Postgres rows whose
    # vectors are already gone. A vector left behind is unreachable by
    # search (hits are resolved through Postgres) but is still derived from
    # the deleted documents, so any that survive the retries are recorded
    # for an operator to remove.
    if vector_keys:
        failed = await delete_vectors(default_client(), vector_keys)
        deleted_counts["lodestone_vectors"] = len(vector_keys) - len(failed)
        if failed:
            logger.error("hard_delete_vectors_left", user_id=str(user_id), keys=failed)
            await audit_record(
                db,
                action="user.hard_delete.vectors_left",
                resource_type="user",
                actor=admin,
                resource_id=user_id,
                # Strings: 63-bit ids lose precision as JSON numbers in JS tools.
                # Not "...keys": the audit log redacts fields named like secrets.
                detail={"lodestone_vector_ids": [str(key) for key in failed]},
            )
            await db.commit()

    return UserHardDeleteResponse(
        message="User and associated data permanently deleted",
        deleted=deleted_counts,
    )
