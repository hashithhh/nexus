"""Manager agent module: runs a turn through the research agent."""

from __future__ import annotations

import time
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.base_agent import BaseAgent, EmitFn, RetrievalHook
from app.agents.researcher import ResearchAgent
from app.core.logging import get_logger

logger = get_logger(__name__)


class ManagerAgent:
    """Receives a request, runs it on the research agent and returns the response."""

    def __init__(self, agent: BaseAgent | None = None) -> None:
        self.agent = agent or ResearchAgent()

    async def process_query(
        self,
        query: str,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        db: AsyncSession | None = None,
        user_id: uuid.UUID | None = None,
        history: list[dict[str, str]] | None = None,
        emit: EmitFn | None = None,
        on_retrieval: RetrievalHook | None = None,
    ) -> dict[str, str | int | bool | list[str] | None]:
        """Run the query.

        With ``emit`` set, publishes SSE v2 events for the real pipeline
        stages: agent_start → (agent-level events) → agent_finish.
        """
        logger.info("manager_processing_query_start", query=query[:50])
        agent = self.agent

        if emit:
            await emit(
                "agent_start",
                {"agent_name": agent.name, "model_used": agent.get_model(model)},
            )

        started = time.monotonic()
        result = await agent.run(
            query=query,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            db=db,
            user_id=user_id,
            history=history,
            emit=emit,
            on_retrieval=on_retrieval,
        )
        duration_ms = int((time.monotonic() - started) * 1000)

        if emit:
            await emit(
                "agent_finish",
                {
                    "agent_name": result.agent_name,
                    "duration_ms": duration_ms,
                    "token_count": agent.last_usage,
                },
            )

        logger.info("manager_processing_query_complete", model=result.model_used)

        return {
            "agent_name": result.agent_name,
            "response": result.response,
            "model_used": result.model_used,
            "token_count": agent.last_usage,
            "flagged": result.flagged,
            "flagged_categories": result.flagged_categories,
        }
