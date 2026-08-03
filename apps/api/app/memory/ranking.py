"""Memory ranking — composite scoring for retrieval results.

Vector similarity alone is a weak relevance signal for memories: an old,
trivial memory can outrank a recent, important one just because it shares
vocabulary with the query. The ranker combines three normalized signals into
one score:

    score = w_sim * similarity + w_imp * importance + w_rec * recency

* **similarity** — cosine similarity from the vector search, clamped to [0, 1].
* **importance** — the memory's stored salience in [0, 1].
* **recency**    — exponential decay with a configurable half-life, so a
  memory loses half its recency signal every `half_life_days`.

The ranker also filters out results below a minimum combined score and
deduplicates near-identical results (token Jaccard), so the fusion layer never
wastes context budget on the same fact twice.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime

from app.core.config import get_settings
from app.memory.persistent import MemorySearchResult
from app.models.rag import Memory


@dataclass(frozen=True)
class RankedMemory:
    """A retrieval result with its component signals and combined score."""

    memory: Memory
    similarity: float
    importance: float
    recency: float
    score: float


class MemoryRanker:
    """Ranks, filters, and deduplicates memory search results."""

    def __init__(
        self,
        *,
        similarity_weight: float | None = None,
        importance_weight: float | None = None,
        recency_weight: float | None = None,
        half_life_days: float | None = None,
        min_score: float | None = None,
        dedup_threshold: float | None = None,
    ) -> None:
        settings = get_settings()
        self.similarity_weight = (
            similarity_weight
            if similarity_weight is not None
            else settings.memory_ranking_similarity_weight
        )
        self.importance_weight = (
            importance_weight
            if importance_weight is not None
            else settings.memory_ranking_importance_weight
        )
        self.recency_weight = (
            recency_weight if recency_weight is not None else settings.memory_ranking_recency_weight
        )
        self.half_life_days = (
            half_life_days if half_life_days is not None else settings.memory_recency_half_life_days
        )
        self.min_score = min_score if min_score is not None else settings.memory_min_combined_score
        self.dedup_threshold = (
            dedup_threshold
            if dedup_threshold is not None
            else settings.memory_result_dedup_threshold
        )

    def rank(
        self,
        results: list[MemorySearchResult],
        *,
        now: datetime | None = None,
        top_k: int | None = None,
    ) -> list[RankedMemory]:
        """Score, filter, deduplicate, and order search results (best first)."""
        reference_time = now or datetime.now(UTC)
        scored = [self._score(result, reference_time) for result in results]
        scored.sort(key=lambda ranked: ranked.score, reverse=True)

        kept: list[RankedMemory] = []
        kept_tokens: list[set[str]] = []
        for ranked in scored:
            if ranked.score < self.min_score:
                continue
            tokens = _tokenize(ranked.memory.content)
            if any(_jaccard(tokens, existing) >= self.dedup_threshold for existing in kept_tokens):
                continue
            kept.append(ranked)
            kept_tokens.append(tokens)
            if top_k is not None and len(kept) >= top_k:
                break
        return kept

    def _score(self, result: MemorySearchResult, now: datetime) -> RankedMemory:
        similarity = min(max(result.score, 0.0), 1.0)
        importance = float((result.memory.memory_metadata or {}).get("importance", 0.5))
        recency = self._recency(result.memory, now)
        score = (
            self.similarity_weight * similarity
            + self.importance_weight * importance
            + self.recency_weight * recency
        )
        return RankedMemory(
            memory=result.memory,
            similarity=similarity,
            importance=importance,
            recency=recency,
            score=score,
        )

    def _recency(self, memory: Memory, now: datetime) -> float:
        """Exponential decay: 1.0 when fresh, 0.5 after one half-life."""
        timestamp = memory.updated_at or memory.created_at
        if timestamp is None:
            return 0.5
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=UTC)
        age_days = max((now - timestamp).total_seconds() / 86_400.0, 0.0)
        return 0.5 ** (age_days / self.half_life_days)


def _tokenize(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)
