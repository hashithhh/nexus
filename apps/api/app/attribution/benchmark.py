"""Measure whether recalibration actually improved retrieval.

The rest of Phase 6 is machinery: it measures causation, learns from it, and
applies what it learned. None of that is worth anything unless the ranking got
better, and "better" has to mean something checkable rather than plausible.

This module supplies the check. It replays every completed attribution run
under the current weights and compares the resulting order against the order
those turns actually saw, scoring both against the *measured* causal labels —
not against human relevance judgements, and not against the model's opinion of
its own output.

Metrics, all computed over the same runs so before/after are directly
comparable:

``precision_at_k``
    Share of the reachable top *k* that causally contributed. The headline.
``mrr``
    Mean reciprocal rank of the first causal chunk. Sensitive to whether the
    best evidence is at the very top, which precision@k is not.
``mean_contributor_rank``
    Average position of causal chunks. Lower is better.

Honest limits, because a benchmark that oversells is worse than none:

* The labels come from the same attribution engine whose output trained the
  weights, so this measures internal consistency of the loop, not ground truth.
* It scores re-ranking of chunks that were *already retrieved*. Evidence the
  original retrieval missed entirely cannot be recovered here, so the numbers
  are an upper bound on what re-ranking alone can fix.
* Runs with no causal edges are skipped: with nothing to find, both rankings
  score identically and including them only dilutes the result.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.attribution.recalibration import load_active_weights, load_document_priors
from app.attribution.replay import DEFAULT_TOP_K, ReplayEntry, replay_retrievals
from app.core.config import get_settings
from app.models.attribution import (
    AttributionClaim,
    AttributionEdge,
    AttributionRetrieval,
    AttributionRun,
)


@dataclass(frozen=True)
class RankingScore:
    """How well one ordering surfaced the evidence that mattered."""

    precision_at_k: float
    mrr: float
    mean_contributor_rank: float


@dataclass(frozen=True)
class BenchmarkReport:
    """Before/after comparison across every measured run."""

    weights_version: int | None
    top_k: int
    runs_evaluated: int
    runs_skipped: int
    contributors_total: int
    baseline: RankingScore
    recalibrated: RankingScore
    runs_improved: int
    runs_regressed: int
    runs_unchanged: int
    notes: list[str] = field(default_factory=list)

    @property
    def applied(self) -> bool:
        return self.weights_version is not None

    @property
    def precision_delta(self) -> float:
        return self.recalibrated.precision_at_k - self.baseline.precision_at_k

    @property
    def mrr_delta(self) -> float:
        return self.recalibrated.mrr - self.baseline.mrr


async def run_benchmark(db: AsyncSession, *, top_k: int = DEFAULT_TOP_K) -> BenchmarkReport:
    """Replay every completed run and score baseline against recalibrated."""
    settings = get_settings()
    weights = await load_active_weights(db)
    priors = await load_document_priors(db) if weights is not None else {}

    runs = (
        (await db.execute(select(AttributionRun).where(AttributionRun.status == "completed")))
        .scalars()
        .all()
    )

    scored_runs: list[list[ReplayEntry]] = []
    improved = regressed = unchanged = 0
    contributors_total = 0
    skipped = 0

    for run in runs:
        retrievals = (
            (
                await db.execute(
                    select(AttributionRetrieval).where(AttributionRetrieval.run_id == run.id)
                )
            )
            .scalars()
            .all()
        )
        contributing = set(
            (
                await db.execute(
                    select(AttributionEdge.retrieval_id)
                    .join(AttributionClaim, AttributionClaim.id == AttributionEdge.claim_id)
                    .where(
                        AttributionClaim.run_id == run.id,
                        AttributionEdge.causal_score > 0,
                    )
                    .distinct()
                )
            )
            .scalars()
            .all()
        )

        # Nothing measured to have caused anything — both orderings score the
        # same, so including the run would only dilute the averages.
        if not retrievals or not contributing:
            skipped += 1
            continue

        result = replay_retrievals(
            list(retrievals),
            contributing,
            weights=weights,
            priors=priors,
            blend_weight=settings.recalibration_blend_weight,
            top_k=top_k,
        )
        contributors_total += result.contributors_total
        # One entry list carries both orderings (original_rank and
        # replayed_rank), so baseline and recalibrated score the same rows.
        scored_runs.append(result.entries)

        if result.improvement > 0:
            improved += 1
        elif result.improvement < 0:
            regressed += 1
        else:
            unchanged += 1

    notes: list[str] = []
    if weights is None:
        notes.append("No weight set is active; recalibrated scores equal the baseline.")
    if not scored_runs:
        notes.append("No run had any measured causal edge, so nothing could be scored.")

    return BenchmarkReport(
        weights_version=None if weights is None else weights.version,
        top_k=top_k,
        runs_evaluated=len(scored_runs),
        runs_skipped=skipped,
        contributors_total=contributors_total,
        baseline=_score(scored_runs, top_k, lambda e: e.original_rank),
        recalibrated=_score(scored_runs, top_k, lambda e: e.replayed_rank),
        runs_improved=improved,
        runs_regressed=regressed,
        runs_unchanged=unchanged,
        notes=notes,
    )


def _score(
    runs: list[list[ReplayEntry]],
    top_k: int,
    rank_of: Callable[[ReplayEntry], int],
) -> RankingScore:
    """Average precision@k, MRR and contributor rank across runs.

    Averaged per run rather than pooled over all chunks, so a single run with
    many retrievals cannot dominate the result.
    """
    precisions: list[float] = []
    reciprocals: list[float] = []
    mean_ranks: list[float] = []

    for entries in runs:
        contributors = [e for e in entries if e.contributed]
        if not contributors:
            continue

        hits = sum(1 for e in contributors if rank_of(e) < top_k)
        # Denominator is the reachable ceiling: a run with 2 causal chunks can
        # never fill a top-5, and scoring it against 5 would understate it.
        reachable = min(top_k, len(entries))
        precisions.append(hits / reachable if reachable else 0.0)

        best = min(rank_of(e) for e in contributors)
        reciprocals.append(1.0 / (best + 1))
        mean_ranks.append(sum(rank_of(e) for e in contributors) / len(contributors))

    if not precisions:
        return RankingScore(precision_at_k=0.0, mrr=0.0, mean_contributor_rank=0.0)

    return RankingScore(
        precision_at_k=sum(precisions) / len(precisions),
        mrr=sum(reciprocals) / len(reciprocals),
        mean_contributor_rank=sum(mean_ranks) / len(mean_ranks),
    )
