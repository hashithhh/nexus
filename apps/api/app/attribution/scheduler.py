"""Fire-and-forget scheduling for attribution capture.

Reuses the existing async job mechanism (``asyncio`` tasks, the same primitive
the streaming endpoint already uses) — no new infrastructure. The task runs on
its own DB session so it never touches the request's session or transaction,
and any failure is swallowed: the request path must not depend on attribution.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from app.attribution.capture import AttributionCaptureService
from app.attribution.engine import CausalAttributionEngine
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.session import get_session_factory
from app.models.job import Job
from app.rag.retrieval.context import RetrievalResult
from app.services.jobs import admit

logger = get_logger(__name__)

# asyncio holds only weak references to tasks; keep strong refs so a
# fire-and-forget capture is not garbage-collected mid-flight.
_pending: set[asyncio.Task[Any]] = set()
_slots: asyncio.Semaphore | None = None


def _capture_slots() -> asyncio.Semaphore:
    global _slots
    if _slots is None:
        settings = get_settings()
        # Leave headroom for interactive requests even on small pools.
        limit = min(settings.attribution_concurrency, max(1, settings.database_pool_size // 2))
        _slots = asyncio.Semaphore(limit)
    return _slots


def schedule_capture(
    *,
    message_id: uuid.UUID,
    query: str,
    answer: str,
    user_id: uuid.UUID | None,
    agent_name: str | None = None,
    model_used: str | None = None,
    retrieval: RetrievalResult | None = None,
) -> asyncio.Task[Any] | None:
    """Schedule attribution capture without blocking the caller.

    Returns the created task (handy for tests/awaiting in shutdown) or ``None``
    when attribution is disabled or the queue is full. Never raises into the caller.
    """
    settings = get_settings()
    if not settings.attribution_enabled:
        return None

    if len(_pending) >= settings.attribution_max_pending:
        logger.warning("attribution_queue_full", message_id=str(message_id))
        return None

    task = asyncio.create_task(
        _run_capture(
            message_id=message_id,
            query=query,
            answer=answer,
            user_id=user_id,
            agent_name=agent_name,
            model_used=model_used,
            retrieval=retrieval,
        )
    )
    _pending.add(task)
    task.add_done_callback(_pending.discard)
    return task


async def _run_capture(**kwargs: Any) -> None:
    """Run one capture on a fresh session, isolating all failures."""
    try:
        factory = get_session_factory()
        async with _capture_slots(), factory() as session:
            owner = kwargs["user_id"]
            key = kwargs["message_id"]
            durable = owner is not None and session.get_bind().dialect.name == "postgresql"
            if durable and await admit(session, owner, "attribution", key) is not None:
                return
            run = await AttributionCaptureService(session).capture(**kwargs)
            if durable:
                session.add(Job(owner_id=owner, kind="attribution", request_key=key, run_id=run.id))
            else:
                await CausalAttributionEngine(session).analyze(run)
            await session.commit()
    except Exception as exc:  # never surfaces to the request path
        logger.warning(
            "attribution_capture_failed",
            message_id=str(kwargs.get("message_id")),
            error=str(exc),
        )


async def drain_captures(timeout: float = 5.0) -> None:
    """Finish queued measurements before disposing pooled connections."""
    global _slots
    if _pending:
        _, remaining = await asyncio.wait(tuple(_pending), timeout=timeout)
        for task in remaining:
            task.cancel()
        if remaining:
            logger.warning("attribution_shutdown_cancelled", count=len(remaining))
            await asyncio.gather(*remaining, return_exceptions=True)
    _slots = None
