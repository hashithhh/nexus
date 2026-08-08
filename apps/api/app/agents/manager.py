"""Manager agent module."""

from __future__ import annotations

import time
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.base_agent import BaseAgent, EmitFn
from app.agents.coder import CodingAgent
from app.agents.researcher import ResearchAgent
from app.agents.router import AgentRouter
from app.agents.writer import WritingAgent
from app.core.logging import get_logger

logger = get_logger(__name__)


class ManagerAgent:
    """Manager Agent that receives requests, delegates to Router, and returns responses."""

    def __init__(
        self,
        router: AgentRouter | None = None,
        research_agent: ResearchAgent | None = None,
        coding_agent: CodingAgent | None = None,
        writing_agent: WritingAgent | None = None,
    ) -> None:
        self.router = router or AgentRouter()
        self.agents: dict[str, BaseAgent] = {
            "ResearchAgent": research_agent or ResearchAgent(),
            "CodingAgent": coding_agent or CodingAgent(),
            "WritingAgent": writing_agent or WritingAgent(),
        }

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
        workspace_ids: list[uuid.UUID] | None = None,
    ) -> dict[str, str | int | bool | list[str] | None]:
        """Process user query by routing to the selected agent and executing it.

        With ``emit`` set, publishes SSE v2 events for the real pipeline
        stages: routing reasoning → agent_start → (agent-level events) →
        agent_finish.
        """
        logger.info("manager_processing_query_start", query=query[:50])

        decision = self.router.decide(query)
        selected_agent_name = decision.agent_name
        agent = self.agents.get(selected_agent_name)

        if not agent:
            logger.warning("manager_route_invalid_fallback", routed=selected_agent_name)
            agent = self.agents["ResearchAgent"]
            selected_agent_name = "ResearchAgent"

        if emit:
            score_text = ", ".join(
                f"{name.removesuffix('Agent').lower()} {score}"
                for name, score in sorted(
                    decision.scores.items(), key=lambda kv: kv[1], reverse=True
                )
            )
            await emit(
                "reasoning",
                {"text": (f"Routing signals — {score_text}. Selected {selected_agent_name}.")},
            )
            await emit(
                "agent_start",
                {
                    "agent_name": selected_agent_name,
                    "model_used": agent.get_model(model),
                },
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
            workspace_ids=workspace_ids,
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

        logger.info(
            "manager_processing_query_complete",
            routed_agent=result.agent_name,
            model=result.model_used,
        )

        return {
            "agent_name": result.agent_name,
            "response": result.response,
            "model_used": result.model_used,
            "token_count": agent.last_usage,
            "flagged": result.flagged,
            "flagged_categories": result.flagged_categories,
        }
