from __future__ import annotations

import re
from collections.abc import Callable, Coroutine
from typing import Any

from app.core.logging import get_logger

logger = get_logger(__name__)


class QueryRewriter:
    """Rewrites user queries to optimize RAG retrieval performance."""

    def __init__(
        self,
        llm_caller: Callable[[str], Coroutine[Any, Any, str]] | None = None,
    ) -> None:
        self.llm_caller = llm_caller

    async def rewrite(self, query: str, history: list[dict[str, str]] | None = None) -> list[str]:
        """Rewrite a user query into one or more search-optimized queries.

        Args:
            query: The raw user query.
            history: Optional list of past messages in the conversation (role/content format).

        Returns:
            A list of search-optimized query variations (at least one, usually the best first).
        """
        if not query.strip():
            return []

        # Try LLM-based rewriting if LLM caller is provided
        if self.llm_caller is not None:
            try:
                rewritten = await self._rewrite_with_llm(query, history or [])
                if rewritten:
                    return rewritten
            except Exception as e:
                logger.warning("query_rewriter_llm_failed", error=str(e))
                # Fallback to rule-based

        return [self._rewrite_rule_based(query, history or [])]

    async def _rewrite_with_llm(
        self, query: str, history: list[dict[str, str]]
    ) -> list[str] | None:
        if self.llm_caller is None:
            return None
        formatted_history = ""
        for msg in history[-5:]:  # look at last 5 turns max
            role = msg.get("role", "user")
            content = msg.get("content", "")
            formatted_history += f"{role.capitalize()}: {content}\n"

        prompt = (
            "You are a query rewriting assistant for a RAG retrieval system.\n"
            "Your task is to rewrite the user's latest query to optimize search retrieval.\n"
            "Analyze the latest query and the conversation history to:\n"
            "1. Resolve pronouns and co-references (e.g. 'it', 'they', 'this', 'that').\n"
            "2. Strip conversational filler (e.g. 'can you tell me', 'what is', 'show me').\n"
            "3. Add key context from the history if needed for the query to be self-contained.\n"
            "4. Add relevant synonyms or search terms if appropriate.\n\n"
            f"Conversation History:\n{formatted_history or 'None'}\n"
            f"Latest Query: {query}\n\n"
            "Output only the best rewritten search queries, one per line. Do not add numbering, preamble, or explanation. "
            "Provide up to 3 variations, with the most specific and descriptive query first."
        )

        response = await self.llm_caller(prompt)
        variations = [line.strip() for line in response.split("\n") if line.strip()]
        # Filter out lines that look like numbers or explanations
        cleaned = []
        for var in variations:
            # remove leading numbers like '1. ', '2. ', etc.
            var = re.sub(r"^\d+[\.\-\s]+", "", var).strip(" \"'*")
            if var and var.lower() not in {"none", "null"} and len(var) > 2:
                cleaned.append(var)
        return cleaned if cleaned else None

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
