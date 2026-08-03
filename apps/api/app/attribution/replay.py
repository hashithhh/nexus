"""Replay a stored reasoning chain against the current ranker.

Attribution records what happened: the query, the chunks retrieved, their
retrieval features, and which of them measurably caused each claim. That is
enough to ask a counterfactual question after the fact — *given what the ranker
has since learned, would this turn have retrieved the same evidence, in the
same order?*

Replay is deliberately deterministic and LLM-free. It re-scores the chunks
already stored for the run and diffs the resulting order against the order the
turn actually saw. It never re-runs retrieval (the corpus may have moved) and
never re-runs claim analysis (that would cost model calls and introduce
sampling noise into what is meant to be a verification tool).

The comparison that matters is ``contributors_in_top_k``: of the chunks
measured to have actually caused a claim, how many would survive into the top
``k`` now versus then. That number going up is the recalibration loop paying
off; going down is a regression, and is the signal a benchmark should track.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.attribution.ranker import RecalibratingRanker
from app.attribution.recalibration import RankerWeights

# Default cut-off for "would this evidence have been seen at all". Retrieval
# ships far more candidates than reach the prompt, so the interesting question
# is about the head of the list, not the tail.
DEFAULT_TOP_K = 5


@dataclass(frozen=True)
class ReplayEntry:
    """One chunk's before/after position."""

    retrieval_id: uuid.UUID
    document_id: uuid.UUID | None
    filename: str | None
    excerpt: str
    #: True when this chunk measurably caused at least one claim.
    contributed: bool
    original_rank: int
    replayed_rank: int
    original_score: float
    replayed_score: float

    @property
    def rank_delta(self) -> int:
        """Positive means the chunk moved *up* (toward rank 0)."""
        return self.original_rank - self.replayed_rank


@dataclass(frozen=True)
class ReplayResult:
    """Outcome of replaying one run."""

    weights_version: int | None
    top_k: int
    entries: list[ReplayEntry]
    contributors_total: int
    contributors_in_top_k_before: int
    contributors_in_top_k_after: int

    @property
    def applied(self) -> bool:
        """False when no weights have been trained — replay is then a no-op."""
        return self.weights_version is not None

    @property
    def changed(self) -> bool:
        return any(entry.rank_delta != 0 for entry in self.entries)

    @property
    def improvement(self) -> int:
        """Net causal chunks gained in the top k. Negative is a regression."""
        return self.contributors_in_top_k_after - self.contributors_in_top_k_before


def replay_retrievals(
    retrievals: list,
    contributing_ids: set,
    *,
    weights: RankerWeights | None,
    priors: dict[object, float],
    blend_weight: float,
    top_k: int = DEFAULT_TOP_K,
) -> ReplayResult:
    """Re-rank stored retrievals under ``weights`` and diff against the original.

    ``retrievals`` are ``AttributionRetrieval`` rows; ``contributing_ids`` the
    ids that at least one causal edge points at. With ``weights`` as ``None``
    the original order is returned unchanged, so a system that has never
    trained replays to itself rather than erroring.
    """
    ordered = sorted(retrievals, key=lambda r: r.rank)

    if weights is None:
        entries = [
            ReplayEntry(
                retrieval_id=row.id,
                document_id=row.document_id,
                filename=row.document_title,
                excerpt=_excerpt(row.content),
                contributed=row.id in contributing_ids,
                original_rank=position,
                replayed_rank=position,
                original_score=row.hybrid_score,
                replayed_score=row.hybrid_score,
            )
            for position, row in enumerate(ordered)
        ]
        return _assemble(entries, weights_version=None, top_k=top_k)

    ranker = RecalibratingRanker(weights, priors, blend_weight)
    scored = [
        (
            row,
            position,
            ranker.apply(
                row.hybrid_score,
                vector_score=row.vector_score,
                keyword_score=row.keyword_score,
                hybrid_score=row.hybrid_score,
                rank=row.rank,
                document_id=row.document_id,
            ),
        )
        for position, row in enumerate(ordered)
    ]
    # Ties keep their original relative order, so a no-op ranker replays to a
    # zero diff rather than to an arbitrary shuffle.
    replayed = sorted(scored, key=lambda item: (-item[2], item[1]))

    new_position = {id(item[0]): index for index, item in enumerate(replayed)}
    entries = [
        ReplayEntry(
            retrieval_id=row.id,
            document_id=row.document_id,
            filename=row.document_title,
            excerpt=_excerpt(row.content),
            contributed=row.id in contributing_ids,
            original_rank=position,
            replayed_rank=new_position[id(row)],
            original_score=row.hybrid_score,
            replayed_score=score,
        )
        for row, position, score in scored
    ]
    return _assemble(entries, weights_version=weights.version, top_k=top_k)


def _assemble(
    entries: list[ReplayEntry], *, weights_version: int | None, top_k: int
) -> ReplayResult:
    contributors = [e for e in entries if e.contributed]
    return ReplayResult(
        weights_version=weights_version,
        top_k=top_k,
        entries=sorted(entries, key=lambda e: e.replayed_rank),
        contributors_total=len(contributors),
        contributors_in_top_k_before=sum(1 for e in contributors if e.original_rank < top_k),
        contributors_in_top_k_after=sum(1 for e in contributors if e.replayed_rank < top_k),
    )


def _excerpt(content: str, limit: int = 240) -> str:
    text = " ".join(content.split())
    return text if len(text) <= limit else f"{text[:limit]}…"
