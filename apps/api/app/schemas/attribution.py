"""Attribution read API schemas (Phase 6).

Read-only projections over the measurement tables. Every claim carries its
span in the answer text plus the chunks measured to have caused it, ordered by
causal score.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class AttributionSource(BaseModel):
    """A retrieved chunk that contributed to a claim."""

    retrieval_id: uuid.UUID
    chunk_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    filename: str | None = None
    excerpt: str = Field(description="Snapshot of the chunk text at answer time")
    rank: int = Field(description="0 = strongest cause for this claim")
    causal_score: float
    necessity: float = Field(description="Support lost when this chunk is removed (leave-one-out)")
    sufficiency: float = Field(description="Support this chunk provides alone")


class AttributionClaimOut(BaseModel):
    """One claim from the answer with its measured causes."""

    claim_index: int
    text: str
    char_start: int
    char_end: int
    support_score: float
    supported: bool = Field(description="False means no retrieved chunk backs this claim")
    sources: list[AttributionSource] = Field(default_factory=list)


class AttributionResponse(BaseModel):
    """Full attribution for one agent turn."""

    run_id: uuid.UUID
    message_id: uuid.UUID
    status: str
    route: str
    query: str
    answer: str
    created_at: datetime
    completed_at: datetime | None = None
    claims: list[AttributionClaimOut] = Field(default_factory=list)
    unsupported_claim_count: int = 0


class RankingScoreOut(BaseModel):
    """How well one ordering surfaced the evidence that mattered."""

    precision_at_k: float
    mrr: float = Field(description="Mean reciprocal rank of the first causal chunk")
    mean_contributor_rank: float = Field(description="Lower is better")


class BenchmarkOut(BaseModel):
    """Before/after retrieval quality across every measured turn.

    Scored against measured causal labels, not human judgements. Two limits
    worth stating wherever these numbers are published: the labels come from
    the same engine that trained the weights, and only chunks that were already
    retrieved can be re-ranked — evidence the original retrieval missed is out
    of reach.
    """

    weights_version: int | None = None
    applied: bool
    top_k: int
    runs_evaluated: int
    runs_skipped: int = Field(description="Runs with no causal edge to score")
    contributors_total: int
    baseline: RankingScoreOut
    recalibrated: RankingScoreOut
    precision_delta: float
    mrr_delta: float
    runs_improved: int
    runs_regressed: int
    runs_unchanged: int
    notes: list[str] = Field(default_factory=list)


class ReplayEntryOut(BaseModel):
    """One chunk's position before and after re-ranking."""

    retrieval_id: uuid.UUID
    document_id: uuid.UUID | None = None
    filename: str | None = None
    excerpt: str
    contributed: bool
    original_rank: int
    replayed_rank: int
    rank_delta: int = Field(description="Positive means the chunk moved up")
    original_score: float
    replayed_score: float


class ReplayOut(BaseModel):
    """Result of replaying a stored reasoning chain under current weights.

    Deterministic and LLM-free: the stored chunks are re-scored, not re-fetched
    and not re-analyzed. ``applied`` is false when nothing has been trained, in
    which case the replay is the original order and every delta is zero.
    """

    message_id: uuid.UUID
    run_id: uuid.UUID
    weights_version: int | None = None
    applied: bool
    changed: bool
    top_k: int
    entries: list[ReplayEntryOut] = Field(default_factory=list)
    contributors_total: int
    contributors_in_top_k_before: int
    contributors_in_top_k_after: int
    improvement: int = Field(
        description="Causal chunks gained in the top k; negative is a regression"
    )


class RecalibrationWeightsOut(BaseModel):
    """A trained weight set, as stored."""

    model_config = ConfigDict(from_attributes=True)

    version: int
    w_vector: float
    w_keyword: float
    w_hybrid: float
    w_rank: float
    w_prior: float
    bias: float
    trained_on_samples: int
    positive_samples: int
    log_loss: float
    trained_at: datetime | None = None


class RecalibrationStatus(BaseModel):
    """Operational view of the learning loop.

    Separates the two switches deliberately: ``training_enabled`` only governs
    whether weights are *learned*, ``applying_enabled`` whether they reach live
    ranking. A deployment can measure and train for weeks before opting in.
    """

    training_enabled: bool
    applying_enabled: bool
    blend_weight: float
    min_samples: int
    measured_samples: int = Field(
        description="Labelled retrievals available to the next training round"
    )
    document_priors: int
    active_weights: RecalibrationWeightsOut | None = None


class TrainingRunOut(BaseModel):
    """Outcome of one training round.

    ``trained`` and ``promoted`` are separate: weights can be fit successfully
    and still not reach live ranking, because hysteresis requires a challenger
    to beat the incumbent on held-out data by a margin.
    """

    trained: bool
    reason: str = Field(
        default="",
        description=(
            "Why the round did not change live ranking: insufficient_samples | "
            "single_class | not_better_than_incumbent"
        ),
    )
    samples: int
    positives: int
    log_loss: float
    version: int | None = None
    promoted: bool = False
    holdout_loss: float = 0.0
    incumbent_loss: float | None = Field(
        default=None,
        description="Held-out loss of the weights currently live; null on the first round",
    )
