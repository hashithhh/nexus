"""Routing module for identifying the target agent based on query keywords.

Provides the AgentRouter class that can route queries to 'ResearchAgent',
'CodingAgent', or 'WritingAgent', with a default fallback.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from re import Pattern

from app.core.logging import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True)
class RouteDecision:
    """Structured routing result for manager and future LLM-based routing."""

    agent_name: str
    scores: dict[str, int]


class AgentRouter:
    """Keyword-based query router to direct questions to the correct specialized agent."""

    def __init__(self) -> None:
        # Regex compiled patterns for each domain
        self._patterns: dict[str, Pattern[str]] = {
            "CodingAgent": re.compile(
                r"\b(code|python|javascript|typescript|js|ts|c\+\+|java|c#|rust|go|html|css|sql|git|"
                r"debug|bug|exception|compile|syntax|refactor|function|class|algorithm|programming|"
                r"script|regex|developer|json|yaml|api|database|fastapi|crud|error|optimize)\b",
                re.IGNORECASE,
            ),
            "WritingAgent": re.compile(
                r"\b(write|essay|draft|blog|article|email|proofread|copywrite|poem|letter|grammar|"
                r"sentence|paragraph|prose|fiction|story|resume|cv|speech|copyedit|typo|document|"
                r"documentation|content)\b",
                re.IGNORECASE,
            ),
            "ResearchAgent": re.compile(
                r"\b(research|summarize|summary|study|analyze|analysis|history|literature|explain|"
                r"explanation|find|fact|facts|overview|survey|report|discover|compare|comparison|"
                r"context|background|data|statistics|who is|what is|why does|how does|technical)\b",
                re.IGNORECASE,
            ),
        }

    def decide(self, query: str) -> RouteDecision:
        """Route a query by keyword score.

        This method is intentionally isolated so an LLM-based router can later
        replace the scoring implementation without changing ManagerAgent.
        """
        scores = {
            agent_name: len(pattern.findall(query))
            for agent_name, pattern in self._patterns.items()
        }

        logger.debug(
            "routing_score_evaluated",
            query=query[:50],
            scores=scores,
        )

        if max(scores.values()) == 0:
            logger.info(
                "routing_default_fallback", reason="no keywords matched", target="ResearchAgent"
            )
            return RouteDecision(agent_name="ResearchAgent", scores=scores)

        selected_agent = max(scores, key=scores.get)  # type: ignore[arg-type]
        logger.info("routing_decision", query=query[:50], selected_agent=selected_agent)
        return RouteDecision(agent_name=selected_agent, scores=scores)

    def route(self, query: str) -> str:
        """Return the selected agent name for compatibility with existing callers."""
        selected_agent = self.decide(query).agent_name
        return selected_agent
