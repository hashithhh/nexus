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

logger = get_logger(__name__)

# asyncio holds only weak references to tasks; keep strong refs so a
# fire-and-forget capture is not garbage-collected mid-flight.
_pending: set[asyncio.Task[Any]] = set()


def schedule_capture(
    *,
    message_id: uuid.UUID,
    query: str,
    answer: str,
    user_id: uuid.UUID | None,
    workspace_ids: list[uuid.UUID] | None = None,
    agent_name: str | None = None,
    model_used: str | None = None,
) -> asyncio.Task[Any] | None:
    """Schedule attribution capture without blocking the caller.

    Returns the created task (handy for tests/awaiting in shutdown) or ``None``
    when attribution is disabled. Never raises into the caller.
    """
    if not get_settings().attribution_enabled:
        return None

    task = asyncio.create_task(
        _run_capture(
            message_id=message_id,
            query=query,
            answer=answer,
            user_id=user_id,
            workspace_ids=workspace_ids,
            agent_name=agent_name,
            model_used=model_used,
        )
    )
    _pending.add(task)
    task.add_done_callback(_pending.discard)
    return task


async def _run_capture(**kwargs: Any) -> None:
    """Run one capture on a fresh session, isolating all failures."""
    try:
        factory = get_session_factory()
        async with factory() as session:
            run = await AttributionCaptureService(session).capture(**kwargs)
            await CausalAttributionEngine(session).analyze(run)
            await session.commit()
    except Exception as exc:  # never surfaces to the request path
        logger.warning(
            "attribution_capture_failed",
            message_id=str(kwargs.get("message_id")),
            error=str(exc),
        )
