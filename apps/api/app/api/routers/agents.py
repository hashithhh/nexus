"""Agents router.

Exposes endpoints for querying the multi-agent system, protected by user
authentication. The streaming endpoint speaks the SSE v2 protocol: every
event carries a ``{type, timestamp, session_id, message_id, payload}``
envelope and is emitted live as the pipeline reaches each stage.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.manager import ManagerAgent
from app.api.deps import CurrentUser, member_workspace_ids
from app.attribution.scheduler import schedule_capture
from app.core.logging import get_logger
from app.core.ratelimit import rate_limit
from app.db.session import get_db
from app.models.user import User
from app.schemas.agents import AgentQueryRequest, AgentQueryResponse

logger = get_logger(__name__)

router = APIRouter(prefix="/agents", tags=["agents"])

DELTA_CHUNK_CHARS = 48


def _history_dicts(payload: AgentQueryRequest) -> list[dict[str, str]] | None:
    if not payload.history:
        return None
    return [{"role": turn.role, "content": turn.content} for turn in payload.history]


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
    manager = ManagerAgent()
    workspace_ids = await member_workspace_ids(db, current_user.id)
    result = await manager.process_query(
        query=payload.query,
        model=payload.model,
        temperature=payload.temperature,
        max_tokens=payload.max_tokens,
        db=db,
        user_id=current_user.id,
        history=_history_dicts(payload),
        workspace_ids=workspace_ids,
    )
    await db.commit()
    # Phase 6: attribution is measured off the request path — fire-and-forget,
    # never awaited, so it adds no latency to the turn.
    schedule_capture(
        message_id=uuid.uuid4(),
        query=payload.query,
        answer=str(result["response"]),
        user_id=current_user.id,
        workspace_ids=workspace_ids,
        agent_name=str(result["agent_name"]),
        model_used=str(result["model_used"]),
    )
    flagged_categories = result.get("flagged_categories")
    return AgentQueryResponse(
        agent_name=str(result["agent_name"]),
        response=str(result["response"]),
        model_used=str(result["model_used"]),
        flagged=bool(result.get("flagged", False)),
        flagged_categories=flagged_categories if isinstance(flagged_categories, list) else [],
    )


@router.post("/query/stream", dependencies=[rate_limit("agent")])
async def query_agents_stream(
    payload: AgentQueryRequest,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """Route and process a query, streaming SSE v2 events.

    Chronological event sequence for a full run::

        reasoning → agent_start → tool_call/tool_result (retrieval)
        → citation* → context_update → source* (memories)
        → telemetry (LLM) → moderation? (flagged/blocked)
        → tool_call/tool_result (memory write, skipped if blocked)
        → agent_finish → delta* → done

    Pipeline-stage events are flushed live while the agent works; response
    text is chunked as ``delta`` events once generation completes (the LLM
    call itself is a single completion). Errors surface as an ``error``
    event since the HTTP status is already 200 mid-stream.
    """
    manager = ManagerAgent()
    session_id = payload.session_id
    message_id = str(uuid.uuid4())
    queue: asyncio.Queue[tuple[str, dict] | None] = asyncio.Queue()

    def envelope(event: str, data: dict) -> str:
        body = {
            "type": event,
            "timestamp": datetime.now(UTC).isoformat(),
            "session_id": session_id,
            "message_id": message_id,
            "payload": data,
        }
        return f"event: {event}\ndata: {json.dumps(body)}\n\n"

    async def emit(event: str, data: dict) -> None:
        await queue.put((event, data))

    async def run_pipeline() -> dict[str, str | int | bool | list[str] | None]:
        try:
            workspace_ids = await member_workspace_ids(db, current_user.id)
            result = await manager.process_query(
                query=payload.query,
                model=payload.model,
                temperature=payload.temperature,
                max_tokens=payload.max_tokens,
                db=db,
                user_id=current_user.id,
                history=_history_dicts(payload),
                emit=emit,
                workspace_ids=workspace_ids,
            )
            await db.commit()
            # Phase 6: measured off the request path (see /agents/query).
            # message_id matches the SSE envelope the client already receives.
            schedule_capture(
                message_id=uuid.UUID(message_id),
                query=payload.query,
                answer=str(result["response"]),
                user_id=current_user.id,
                workspace_ids=workspace_ids,
                agent_name=str(result["agent_name"]),
                model_used=str(result["model_used"]),
            )
            return result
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
            except Exception as exc:
                logger.exception("agent_stream_failed", error=str(exc))
                yield envelope("error", {"message": "Agent processing failed."})
                return

            text = str(result["response"])
            for start in range(0, len(text), DELTA_CHUNK_CHARS):
                yield envelope("delta", {"text": text[start : start + DELTA_CHUNK_CHARS]})

            token_count = result.get("token_count")
            yield envelope(
                "done",
                {"usage": {"total_tokens": token_count}} if isinstance(token_count, int) else {},
            )
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
