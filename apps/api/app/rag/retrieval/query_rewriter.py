from __future__ import annotations

import re
from collections.abc import Callable, Coroutine
from typing import Any

from app.core.logging import get_logger

logger = get_logger(__name__)


# Sent as the system prompt. The answering agent's own prompt tells it to refuse
# when the context lacks an answer, and with it a model returned that refusal as
# the search query.
REWRITER_PROMPT = (
    "You turn a follow-up question into one search query that makes sense without "
    "the conversation. Replace words such as 'it' and 'that one' with what they "
    "refer to. Keep the subject of the latest question; never go back to an earlier "
    "question. Do not answer the question. Reply with the search query only."
)


class QueryRewriter:
    """Turns a user's question into the queries to search with.

    The user's own words always come first. A follow-up question may also get one
    rewrite from the model, which is searched as well and never instead: a wrong
    rewrite can then add a passage but not hide one.
    """

    def __init__(
        self,
        llm_caller: Callable[[str], Coroutine[Any, Any, str]] | None = None,
    ) -> None:
        self.llm_caller = llm_caller

    async def rewrite(self, query: str, history: list[dict[str, str]] | None = None) -> list[str]:
        if not query.strip():
            return []
        queries = [self._rewrite_rule_based(query, history or [])]
        # A first question has nothing to resolve, so it costs no model call.
        if self.llm_caller is not None and history:
            try:
                rewritten = await self._rewrite_with_llm(query, history)
                if rewritten and rewritten not in queries:
                    queries.append(rewritten)
            except Exception as e:
                logger.warning("query_rewriter_llm_failed", error=str(e))
        return queries

    async def _rewrite_with_llm(self, query: str, history: list[dict[str, str]]) -> str | None:
        assert self.llm_caller is not None
        turns = "\n".join(
            f"{turn.get('role', 'user').capitalize()}: {turn.get('content', '')}"
            for turn in history[-5:]
        )
        response = await self.llm_caller(f"Conversation:\n{turns}\n\nLatest question: {query}")
        lines = [
            re.sub(r"^\d+[.\-)\s]+", "", line).strip(" \"'*") for line in response.splitlines()
        ]
        return next((line for line in lines if len(line) > 2), None)

    def _rewrite_rule_based(self, query: str, history: list[dict[str, str]]) -> str:
        """Deterministic fallback when LLM is unavailable or fails."""
        cleaned = query.strip()
        # Remove common search phrases / conversational filler
        fillers = [
            r"^(?:please\s+)?(?:tell\s+me|show\s+me|find|search|explain|what\s+is|how\s+to|do\s+you\s+know|can\s+you)\s+",
            r"^(?:question|query|request):\s*",
            r"\b(?:please|thank\s+you|thanks)\b",
        ]
        for pattern in fillers:
            cleaned = re.sub(pattern, "", cleaned, flags=re.IGNORECASE).strip()

        # Handle simple co-references if history is present
        if history:
            last_assistant_msg = ""
            for msg in reversed(history):
                if msg.get("role") == "assistant":
                    last_assistant_msg = msg.get("content", "")
                    break

            if last_assistant_msg:
                # If query contains "it", "this", "that" etc., try to extract last nouns from assistant response
                pronouns = r"\b(?:it|this|that|them|they|these|those)\b"
                if re.search(pronouns, cleaned, re.IGNORECASE):
                    # Find a potential topic in assistant's msg: match typical tech keywords
                    # Simple heuristic: look for capitalized words, quoted words, or alphanumeric terms
                    matches = re.findall(
                        r'"([^"]+)"|\b([A-Z][a-zA-Z0-9_\-\.]+)\b', last_assistant_msg
                    )
                    topics = [m[0] or m[1] for m in matches if m[0] or m[1]]
                    # Filter out common stop words from matched topics
                    # Only grammatical/conversational words — never domain terms
                    # (Python, FastAPI, Nexus, ...), which are exactly the
                    # topics a co-reference should resolve to.
                    stopwords = {
                        "I",
                        "The",
                        "A",
                        "An",
                        "And",
                        "But",
                        "Or",
                        "If",
                        "It",
                        "This",
                        "That",
                        "These",
                        "Those",
                        "Great",
                        "Sure",
                        "Yes",
                        "No",
                        "Okay",
                        "Ok",
                        "Hello",
                        "Hi",
                        "We",
                        "You",
                        "They",
                        "He",
                        "She",
                    }
                    filtered_topics = [t for t in topics if t not in stopwords]
                    if filtered_topics:
                        cleaned = f"{cleaned} (context: {filtered_topics[0]})"

        return cleaned if cleaned else query
