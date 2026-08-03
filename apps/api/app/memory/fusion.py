"""Memory fusion — compresses ranked memories into an LLM-ready context block.

This is the bridge between retrieval and generation. Given the ranked results
for a query, `build_memory_context` produces a compact, structured block:

    ### Memory Context
    User Profile Context:
    - User works at Acme (relevance: high)
    Key Preferences:
    - User prefers dark mode
    Relevant Past Memories:
    - User discussed: deployment strategies for FastAPI

Design constraints:
* **Token budget** — the block never exceeds `token_budget` (approximated at
  4 characters/token), so memory can't crowd the actual query out of context.
* **Priority order** — memories are admitted in rank order (best first) across
  all sections, so when the budget runs out, only the weakest are dropped.
* **Structured sections** — profile facts, preferences, and everything else
  are grouped so the LLM can treat them differently (stable identity vs.
  soft preferences vs. episodic context).
"""

from __future__ import annotations

from app.core.config import get_settings
from app.memory.ranking import RankedMemory

_CHARS_PER_TOKEN = 4

_HEADER = "### Memory Context (long-term knowledge about this user)"
_PROFILE_SECTION = "User Profile Context:"
_PREFERENCES_SECTION = "Key Preferences:"
_MEMORIES_SECTION = "Relevant Past Memories:"

# memory_type → section routing. Legacy types (semantic/episodic/procedural)
# map onto the closest section so pre-Milestone-3 memories still render.
_PROFILE_TYPES = {"fact", "semantic"}
_PREFERENCE_TYPES = {"preference"}


class MemoryContextBuilder:
    """Builds the structured memory block injected into LLM prompts."""

    def __init__(self, *, token_budget: int | None = None) -> None:
        settings = get_settings()
        self.token_budget = (
            token_budget if token_budget is not None else settings.memory_context_token_budget
        )

    def build_memory_context(self, user_query: str, memories: list[RankedMemory]) -> str:
        """Compress ranked memories into one structured, budget-bounded block.

        `user_query` is accepted for interface completeness and future
        query-conditional formatting; admission order is the rank order, which
        is already query-conditioned by the retrieval step.
        """
        if not memories:
            return ""

        sections: dict[str, list[str]] = {
            _PROFILE_SECTION: [],
            _PREFERENCES_SECTION: [],
            _MEMORIES_SECTION: [],
        }
        used = len(_HEADER) + 1
        budget_chars = self.token_budget * _CHARS_PER_TOKEN

        for ranked in memories:
            line = f"- {ranked.memory.content.strip()}"
            section = self._section_for(ranked)
            # A section's title is paid for by the first line admitted to it.
            cost = len(line) + 1 + (len(section) + 1 if not sections[section] else 0)
            if used + cost > budget_chars:
                break
            sections[section].append(line)
            used += cost

        parts: list[str] = [_HEADER]
        for title, lines in sections.items():
            if lines:
                parts.append(title)
                parts.extend(lines)
        # Only the header survived → nothing fit the budget.
        if len(parts) == 1:
            return ""
        return "\n".join(parts)

    def inject_into_prompt(self, user_query: str, context: str) -> str:
        """Prepend the memory block to the query, keeping the query dominant."""
        # Deferred import: fusion is a low-level module retrieval_fusion builds on.
        from app.memory.retrieval_fusion import build_grounded_prompt

        return build_grounded_prompt(user_query, context, "memories")

    def _section_for(self, ranked: RankedMemory) -> str:
        memory_type = ranked.memory.memory_type
        tags = set((ranked.memory.memory_metadata or {}).get("tags", []))
        if memory_type in _PREFERENCE_TYPES or "preference" in tags:
            return _PREFERENCES_SECTION
        if memory_type in _PROFILE_TYPES and (
            not tags or tags & {"identity", "work", "skill", "tooling", "habit"}
        ):
            return _PROFILE_SECTION
        return _MEMORIES_SECTION
