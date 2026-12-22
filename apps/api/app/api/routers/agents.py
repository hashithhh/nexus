"""Agents router.

Exposes endpoints for asking questions about documents, protected by user
authentication. The streaming endpoint speaks the SSE v2 protocol: every
event carries a ``{type, timestamp, session_id, message_id, payload}``
envelope and is emitted live as the pipeline reaches each stage.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.base_agent import (
    AgentConfigurationError,
    AgentLLMCallError,
    ContentSafetyError,
    EmitFn,
)
from app.agents.manager import ManagerAgent
from app.api.deps import CurrentUser
from app.attribution.scheduler import schedule_capture
from app.core import cache
from app.core.config import get_settings
from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.core.ratelimit import rate_limit
from app.db.session import get_db
from app.models.usage import TurnUsage
from app.models.user import User
from app.rag.retrieval.context import RetrievalResult
from app.schemas.agents import AgentQueryRequest, AgentQueryResponse
from app.services.usage import Meter, meter, midnight, record_start

logger = get_logger(__name__)

router = APIRouter(prefix="/agents", tags=["agents"])

DELTA_CHUNK_CHARS = 48


def _history_dicts(payload: AgentQueryRequest) -> list[dict[str, str]] | None:
    if not payload.history:
        return None
    return [{"role": turn.role, "content": turn.content} for turn in payload.history]


@router.get("/activity")
async def activity(
    current_user: User = CurrentUser, db: AsyncSession = Depends(get_db)
) -> dict[str, int | None]:
    rows = (
        await db.execute(
            select(
                TurnUsage.state,
                func.count(),
                func.sum(TurnUsage.calls),
                func.sum(TurnUsage.tokens),
                func.sum(TurnUsage.duration_ms),
            )
            .where(TurnUsage.owner_id == current_user.id, TurnUsage.created_at >= midnight())
            .group_by(TurnUsage.state)
        )
    ).all()
    counts = {row[0]: row[1] for row in rows}
    total = sum(counts.values())
    completed = counts.get("completed", 0)
    return {
        "turns": total,
        "completed": completed,
        "failed": counts.get("failed", 0),
        "calls": sum(r[2] for r in rows),
        "tokens": sum(r[3] for r in rows),
        "mean_ms": round(sum(r[4] or 0 for r in rows if r[0] == "completed") / completed)
        if completed
        else None,
    }


async def _process_turn(
    payload: AgentQueryRequest,
    user_id: uuid.UUID,
    db: AsyncSession,
    message_id: uuid.UUID,
    emit: EmitFn | None = None,
) -> dict[str, str | int | bool | list[str] | None]:
    await record_start(db, user_id, message_id)
    usage = Meter()
    token = meter.set(usage)
    start = time.monotonic()
    state = "failed"
    try:
        result, snapshot = await _generate(payload, user_id, db, emit)
        state = "completed"
    except asyncio.CancelledError:
        state = "cancelled"
        raise
    finally:
        meter.reset(token)
        try:
            if state != "completed":
                await db.rollback()
            await db.execute(
                update(TurnUsage)
                .where(TurnUsage.id == message_id)
                .values(
                    state=state,
                    calls=usage.calls,
                    tokens=usage.tokens,
                    duration_ms=int((time.monotonic() - start) * 1000),
                )
            )
            await db.commit()
        except Exception:
            logger.warning("usage_finalization_failed", message_id=str(message_id))

    # Phase 6: attribution is measured off the request path — fire-and-forget,
    # never awaited, so it adds no latency to the turn.
    schedule_capture(
        message_id=message_id,
        retrieval=snapshot,
        query=payload.query,
        answer=str(result["response"]),
        user_id=user_id,
        agent_name=str(result["agent_name"]),
        model_used=str(result["model_used"]),
    )
    return result


async def _generate(
    payload: AgentQueryRequest,
    user_id: uuid.UUID,
    db: AsyncSession,
    emit: EmitFn | None = None,
) -> tuple[dict[str, str | int | bool | list[str] | None], RetrievalResult | None]:
    manager = ManagerAgent()
    # Query rewriting may call the LLM before any retrieval SQL.
    await db.commit()
    snapshot: RetrievalResult | None = None

    async def finish_read(retrieval: RetrievalResult) -> None:
        nonlocal snapshot
        # Release the request connection during generation.
        await db.commit()
        snapshot = retrieval

    result = await manager.process_query(
        query=payload.query,
        model=payload.model,
        emit=emit,
        on_retrieval=finish_read,
        temperature=payload.temperature,
        max_tokens=payload.max_tokens,
        db=db,
        user_id=user_id,
        history=_history_dicts(payload),
    )
    await db.commit()
    return result, snapshot


@router.post(
    "/query",
    response_model=AgentQueryResponse,
    # Every call here spends model tokens, so it gets the tightest budget in
    # the app — this is the limit that actually protects the bill.
    dependencies=[rate_limit("agent")],
)
async def query_agents(
    payload: AgentQueryRequest,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> AgentQueryResponse:
    """Route and process a query using the manager agent."""
    message_id = uuid.uuid4()
    result = await _process_turn(payload, current_user.id, db, message_id)
    flagged_categories = result.get("flagged_categories")
    return AgentQueryResponse(
        message_id=message_id,
        agent_name=str(result["agent_name"]),
        response=str(result["response"]),
        model_used=str(result["model_used"]),
        flagged=bool(result.get("flagged", False)),
        flagged_categories=flagged_categories if isinstance(flagged_categories, list) else [],
    )


@router.post(
    "/query/stream",
    dependencies=[rate_limit("agent")],
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "SSE v2 event stream; see docs/SSE_PROTOCOL.md.",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    },
)
async def query_agents_stream(
    payload: AgentQueryRequest,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """Route and process a query, streaming SSE v2 events.

    Chronological event sequence for a full run::

        agent_start → tool_call/tool_result (retrieval) → citation*
        → telemetry (LLM) → moderation? (flagged/blocked)
        → agent_finish → delta* → done

    Pipeline-stage events are flushed live while the agent works; response
    text is chunked as ``delta`` events once generation completes (the LLM
    call itself is a single completion). Errors surface as an ``error``
    event since the HTTP status is already 200 mid-stream.
    """
    owner = current_user.id
    session_id = payload.session_id
    message_id = str(uuid.uuid4())
    queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

    def envelope(event: str, data: dict[str, Any]) -> str:
        body = {
            "type": event,
            "timestamp": datetime.now(UTC).isoformat(),
            "session_id": session_id,
            "message_id": message_id,
            "payload": data,
        }
        return f"event: {event}\ndata: {json.dumps(body)}\n\n"

    async def emit(event: str, data: dict[str, Any]) -> None:
        await queue.put((event, data))

    async def run_pipeline() -> dict[str, str | int | bool | list[str] | None]:
        try:
            return await _process_turn(payload, owner, db, uuid.UUID(message_id), emit)
        finally:
            await queue.put(None)

    async def event_stream() -> AsyncIterator[str]:
        task = asyncio.create_task(run_pipeline())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield envelope(*item)

            try:
                result = await task
            except (
                AgentConfigurationError,
                AgentLLMCallError,
                ContentSafetyError,
            ) as exc:
                yield envelope("error", {"code": exc.code, "message": exc.message})
                return
            except Exception as exc:
                logger.exception("agent_stream_failed", error=str(exc))
                yield envelope("error", {"message": "Agent processing failed."})
                return

            text = str(result["response"])
            count = result.get("token_count")
            final = {"usage": {"total_tokens": count}} if isinstance(count, int) else {}
            chunks = [
                text[i : i + DELTA_CHUNK_CHARS] for i in range(0, len(text), DELTA_CHUNK_CHARS)
            ]
            if get_settings().stream_replay_seconds and len(text) <= 131072:
                try:
                    async with asyncio.timeout(0.25):
                        await cache.set_one(
                            "stream",
                            f"{owner}:{message_id}",
                            {"chunks": chunks, "session_id": session_id, "final": final},
                            ttl_seconds=get_settings().stream_replay_seconds,
                        )
                except TimeoutError:
                    logger.warning("stream_cache_timeout")
            for chunk in chunks:
                yield envelope("delta", {"text": chunk})
            yield envelope("done", final)
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get(
    "/query/stream/{message_id}",
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "SSE v2 event stream; see docs/SSE_PROTOCOL.md.",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    },
)
async def resume(
    message_id: uuid.UUID,
    after: int = Query(ge=0),
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """Replay only completed answer chunks. Never restart a provider call."""
    owner = current_user.id
    await db.commit()
    saved = (
        await cache.get("stream", f"{owner}:{message_id}")
        if get_settings().stream_replay_seconds
        else None
    )
    if (
        not isinstance(saved, dict)
        or not isinstance(saved.get("chunks"), list)
        or after > len(saved["chunks"])
    ):
        raise NotFoundError("Response unavailable or expired.")

    async def events() -> AsyncIterator[str]:
        for event, data in [
            *(("delta", {"text": piece}) for piece in saved["chunks"][after:]),
            ("done", saved["final"]),
        ]:
            body = {
                "type": event,
                "timestamp": datetime.now(UTC).isoformat(),
                "session_id": saved["session_id"],
                "message_id": str(message_id),
                "payload": data,
            }
            yield f"event: {event}\ndata: {json.dumps(body)}\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
