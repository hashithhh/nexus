"""Chat session persistence endpoints.

Conversations are owned by the authenticated user, soft-deleted (kept in
the database with ``deleted_at`` set), and store their messages in the
web client's shape so sync is a verbatim round-trip.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser, require_share_rights
from app.api.routers.collab import manager
from app.core.exceptions import NotFoundError
from app.db.session import get_db
from app.models.chat import ChatMessage, ChatSession
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.schemas.common import Message
from app.schemas.sessions import (
    MessageListResponse,
    MessagesReplace,
    SessionCreate,
    SessionDetail,
    SessionListResponse,
    SessionMessage,
    SessionRead,
    SessionUpdate,
)

router = APIRouter(prefix="/sessions", tags=["sessions"])


def _to_wire(message: ChatMessage) -> SessionMessage:
    # SQLite returns naive datetimes even for timezone=True columns; the
    # stored value is always UTC, so pin it before converting to epoch ms.
    created = message.client_created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    return SessionMessage(
        id=message.id,
        role=message.role,  # type: ignore[arg-type]
        content=message.content,
        agentName=message.agent_name,
        modelUsed=message.model_used,
        error=message.error,
        interrupted=message.interrupted,
        sources=message.sources,
        toolCalls=message.tool_calls,
        reasoning=message.reasoning,
        serverMessageId=message.server_message_id,
        createdAt=int(created.timestamp() * 1000),
    )


def _to_row(session_id: uuid.UUID, message: SessionMessage) -> ChatMessage:
    return ChatMessage(
        id=message.id,
        session_id=session_id,
        role=message.role,
        content=message.content,
        agent_name=message.agentName,
        model_used=message.modelUsed,
        error=message.error,
        interrupted=message.interrupted,
        sources=message.sources,
        tool_calls=message.toolCalls,
        reasoning=message.reasoning,
        server_message_id=message.serverMessageId,
        client_created_at=datetime.fromtimestamp(message.createdAt / 1000, tz=UTC),
    )


async def _insert_or_reload(
    db: AsyncSession, session: ChatSession, owner_id: uuid.UUID
) -> ChatSession:
    """Insert a session row, tolerating a concurrent insert of the same id.

    Two clients (or a create racing a messages upsert) can insert the same
    client-generated id simultaneously; the loser reloads the winner's row
    instead of surfacing a 500. Foreign-owned rows still read as absent.
    """
    db.add(session)
    try:
        await db.flush()
        return session
    except IntegrityError:
        await db.rollback()
        existing = (
            await db.execute(select(ChatSession).where(ChatSession.id == session.id))
        ).scalar_one_or_none()
        if existing is None or existing.owner_id != owner_id:
            raise NotFoundError("Session not found") from None
        return existing


async def _owned_session(
    session_id: uuid.UUID,
    user: User,
    db: AsyncSession,
    *,
    with_messages: bool = False,
) -> ChatSession:
    stmt = select(ChatSession).where(
        ChatSession.id == session_id,
        ChatSession.owner_id == user.id,
        ChatSession.deleted_at.is_(None),
    )
    if with_messages:
        stmt = stmt.options(selectinload(ChatSession.messages))
    session = (await db.execute(stmt)).scalar_one_or_none()
    if session is None:
        raise NotFoundError("Session not found")
    return session


async def _accessible_session(
    session_id: uuid.UUID,
    user: User,
    db: AsyncSession,
    *,
    with_messages: bool = False,
) -> ChatSession:
    """A session the user may READ: their own, or one shared with a
    workspace they belong to. Writes still go through _owned_session."""
    stmt = select(ChatSession).where(
        ChatSession.id == session_id,
        ChatSession.deleted_at.is_(None),
    )
    if with_messages:
        stmt = stmt.options(selectinload(ChatSession.messages))
    session = (await db.execute(stmt)).scalar_one_or_none()
    if session is None:
        raise NotFoundError("Session not found")
    if session.owner_id == user.id:
        return session
    if session.workspace_id is not None:
        membership = (
            await db.execute(
                select(WorkspaceMember)
                .join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
                .where(
                    WorkspaceMember.workspace_id == session.workspace_id,
                    WorkspaceMember.user_id == user.id,
                    Workspace.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if membership is not None:
            return session
    raise NotFoundError("Session not found")


@router.get("", response_model=SessionListResponse)
async def list_sessions(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> SessionListResponse:
    """List the user's sessions, most recently updated first."""
    base = select(ChatSession).where(
        ChatSession.owner_id == current_user.id,
        ChatSession.deleted_at.is_(None),
    )
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
    rows = (
        (await db.execute(base.order_by(ChatSession.updated_at.desc()).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    return SessionListResponse(
        items=[SessionRead.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=SessionRead, status_code=status.HTTP_201_CREATED)
async def create_session(
    payload: SessionCreate,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> SessionRead:
    """Create a session. Idempotent for a client-supplied id the user owns."""
    if payload.id is not None:
        existing = (
            await db.execute(
                select(ChatSession).where(
                    ChatSession.id == payload.id,
                    ChatSession.owner_id == current_user.id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            # Offline-first clients may retry creation after a sync — revive
            # soft-deleted rows rather than failing the sync.
            existing.deleted_at = None
            existing.title = payload.title
            existing.pinned = payload.pinned
            await db.commit()
            return SessionRead.model_validate(existing)

    session = ChatSession(
        title=payload.title,
        pinned=payload.pinned,
        owner_id=current_user.id,
    )
    if payload.id is not None:
        session.id = payload.id
    session = await _insert_or_reload(db, session, current_user.id)
    await db.commit()
    return SessionRead.model_validate(session)


@router.get("/{session_id}", response_model=SessionDetail)
async def get_session(
    session_id: uuid.UUID,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> SessionDetail:
    """Fetch one session with its full ordered message history.

    Readable by the owner or by members of the workspace it's shared with.
    """
    session = await _accessible_session(session_id, current_user, db, with_messages=True)
    return SessionDetail(
        id=session.id,
        title=session.title,
        pinned=session.pinned,
        workspace_id=session.workspace_id,
        created_at=session.created_at,
        updated_at=session.updated_at,
        messages=[_to_wire(m) for m in session.messages],
    )


@router.patch("/{session_id}", response_model=SessionRead)
async def update_session(
    session_id: uuid.UUID,
    payload: SessionUpdate,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> SessionRead:
    """Rename, pin/unpin, or share/unshare a session (owner only)."""
    session = await _owned_session(session_id, current_user, db)
    if payload.title is not None:
        session.title = payload.title
    if payload.pinned is not None:
        session.pinned = payload.pinned
    share_event: tuple[uuid.UUID, str] | None = None
    if "workspace_id" in payload.model_fields_set:
        previous = session.workspace_id
        if payload.workspace_id is not None:
            await require_share_rights(db, current_user, payload.workspace_id)
            share_event = (payload.workspace_id, "session_shared")
        elif previous is not None:
            share_event = (previous, "session_unshared")
        session.workspace_id = payload.workspace_id
    await db.commit()
    if share_event is not None:
        target_ws, event_type = share_event
        await manager.broadcast(
            target_ws,
            event_type,
            {"sessionId": str(session.id), "title": session.title},
            user={"id": str(current_user.id), "email": current_user.email},
        )
    return SessionRead.model_validate(session)


@router.delete("/{session_id}", response_model=Message)
async def delete_session(
    session_id: uuid.UUID,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Message:
    """Soft-delete a session (recoverable server-side, hidden from reads)."""
    session = await _owned_session(session_id, current_user, db)
    session.deleted_at = datetime.now(UTC)
    await db.commit()
    return Message(message="Session deleted")


@router.get("/{session_id}/messages", response_model=MessageListResponse)
async def list_messages(
    session_id: uuid.UUID,
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> MessageListResponse:
    """List a session's messages in conversation order."""
    await _owned_session(session_id, current_user, db)
    base = select(ChatMessage).where(ChatMessage.session_id == session_id)
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
    rows = (
        (
            await db.execute(
                base.order_by(ChatMessage.client_created_at.asc()).limit(limit).offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return MessageListResponse(
        items=[_to_wire(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("/{session_id}/messages", response_model=Message)
async def replace_messages(
    session_id: uuid.UUID,
    payload: MessagesReplace,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Message:
    """Replace the session's message history (client-owned, pushed whole).

    Upsert semantics: an offline-first client may push messages before (or
    concurrently with) the session-create call, so an id that was *never
    created* is created here rather than failing the sync. A **soft-deleted**
    session is treated as absent (404) — a stale or in-flight message push
    must never resurrect a conversation the user deleted. Foreign-owned ids
    also 404 — the upsert can never attach to or reveal another user's data.
    """
    existing = (
        await db.execute(select(ChatSession).where(ChatSession.id == session_id))
    ).scalar_one_or_none()

    if existing is not None and existing.owner_id != current_user.id:
        raise NotFoundError("Session not found")
    if existing is not None and existing.deleted_at is not None:
        raise NotFoundError("Session not found")

    if existing is not None:
        session = existing
    else:
        first_user_turn = next((m.content for m in payload.messages if m.role == "user"), "")
        cleaned = " ".join(first_user_turn.split())
        title = (f"{cleaned[:48]}…" if len(cleaned) > 48 else cleaned) or "New chat"
        session = await _insert_or_reload(
            db,
            ChatSession(
                id=session_id,
                owner_id=current_user.id,
                title=title,
                pinned=False,
            ),
            current_user.id,
        )

    await db.execute(delete(ChatMessage).where(ChatMessage.session_id == session_id))
    for message in payload.messages:
        db.add(_to_row(session_id, message))
    session.updated_at = datetime.now(UTC)
    await db.commit()
    return Message(message=f"Stored {len(payload.messages)} messages")


@router.get("/{session_id}/export", response_model=None)
async def export_session(
    session_id: uuid.UUID,
    format: str = Query(default="markdown", pattern="^(markdown|json)$"),
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> JSONResponse | PlainTextResponse:
    """Download a conversation as markdown or JSON.

    Available to anyone with read access (owner or workspace member).
    """
    session = await _accessible_session(session_id, current_user, db, with_messages=True)
    stem = (
        "".join(c if c.isalnum() or c in " -_" else "_" for c in session.title).strip()[:60]
        or "conversation"
    )

    if format == "json":
        body = {
            "id": str(session.id),
            "title": session.title,
            "created_at": session.created_at.isoformat(),
            "updated_at": session.updated_at.isoformat(),
            "messages": [_to_wire(m).model_dump() for m in session.messages],
        }
        return JSONResponse(
            content=jsonable_encoder(body),
            headers={"Content-Disposition": f'attachment; filename="{stem}.json"'},
        )

    lines = [f"# {session.title}", ""]
    for m in session.messages:
        wire = _to_wire(m)
        speaker = "You" if wire.role == "user" else (wire.agentName or "Assistant")
        stamp = datetime.fromtimestamp(wire.createdAt / 1000, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")
        lines.append(f"## {speaker} — {stamp}")
        lines.append("")
        lines.append(wire.content)
        if wire.sources:
            lines.append("")
            lines.append("**Sources:**")
            for s in wire.sources:
                name = s.get("name") or s.get("title") or "source"
                lines.append(f"- {name}")
        lines.append("")
    return PlainTextResponse(
        "\n".join(lines),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{stem}.md"'},
    )
