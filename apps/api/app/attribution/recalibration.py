"""Recalibrate retrieval ranking from measured outcomes.

Phase 3 ranks candidates by similarity — a *prior* about what should be useful.
Phase 6 measured what actually was useful: every attributed turn produced, for
each retrieved chunk, its retrieval features and whether it causally
contributed to a claim. That is a labelled dataset, so ranking becomes a
supervised problem instead of a hand-tuned constant.

    features  (vector_score, keyword_score, hybrid_score, rank, doc_prior)
    label     1 if the chunk causally contributed to any claim, else 0
    model     logistic regression, fit by batch gradient descent

Two artifacts are produced and versioned:

* a :class:`RetrievalWeightSet` — how much each feature should count;
* :class:`RetrievalDocumentPrior` rows — how useful each document has proven,
  shrunk toward the global rate so a document seen twice cannot outrank one
  with a long track record.

Training reads only historical measurements and never touches the request
path. Until a weight set exists the ranker falls back to Phase 3 behaviour, so
a cold system behaves exactly as it did before.
"""

from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.attribution import AttributionEdge, AttributionRetrieval, AttributionRun
from app.models.recalibration import RetrievalDocumentPrior, RetrievalWeightSet

logger = get_logger(__name__)

# Shrinkage strength for document priors: a document needs roughly this many
# observations before its own rate outweighs the global rate.
_PRIOR_SHRINKAGE = 5.0

# Gradient descent. Ranking data is small and low-dimensional, so a fixed
# schedule with L2 regularisation is enough — and keeps this dependency-free.
_LEARNING_RATE = 0.5
_EPOCHS = 200
_L2 = 0.01

# Hysteresis. Every Nth sample is held out of training and used only to judge
# challenger against incumbent, so promotion is decided on data neither set of
# weights was fit to. Below _MIN_SPLIT usable rows on either side the split is
# abandoned and both are judged on the full set — still a fair comparison,
# just a less independent one.
_HOLDOUT_EVERY = 4
_MIN_SPLIT = 2


@dataclass(frozen=True)
class RankerWeights:
    """Feature weights used to score a retrieval candidate."""

    version: int
    w_vector: float = 0.0
    w_keyword: float = 0.0
    w_hybrid: float = 0.0
    w_rank: float = 0.0
    w_prior: float = 0.0
    bias: float = 0.0

    def score(
        self,
        *,
        vector_score: float,
        keyword_score: float,
        hybrid_score: float,
        rank: int,
        document_prior: float,
    ) -> float:
        """Probability this candidate will causally contribute, in [0, 1]."""
        z = (
            self.w_vector * vector_score
            + self.w_keyword * keyword_score
            + self.w_hybrid * hybrid_score
            + self.w_rank * _rank_feature(rank)
            + self.w_prior * document_prior
            + self.bias
        )
        return _sigmoid(z)


@dataclass(frozen=True)
class TrainingSample:
    """One measured retrieval outcome."""

    vector_score: float
    keyword_score: float
    hybrid_score: float
    rank: int
    document_prior: float
    label: int


@dataclass(frozen=True)
class TrainingResult:
    """Outcome of one training round.

    ``trained`` and ``promoted`` are deliberately separate: a round can fit
    perfectly good weights and still decline to put them live because the
    incumbent is as good or better. That is hysteresis working, not a failure.
    """

    weights: RankerWeights | None
    samples: int
    positives: int
    log_loss: float
    trained: bool
    reason: str = ""
    promoted: bool = False
    # Held-out loss of the challenger, and of the incumbent it was judged
    # against (None when there was no incumbent — the first round always wins).
    holdout_loss: float = 0.0
    incumbent_loss: float | None = None


class RecalibrationLearner:
    """Fits ranking weights and document priors from attribution measurements."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def train(self) -> TrainingResult:
        """Run one training round over all completed attribution runs."""
        settings = get_settings()
        samples, doc_stats = await self._collect()

        if len(samples) < settings.recalibration_min_samples:
            logger.info(
                "recalibration_skipped_insufficient_data",
                samples=len(samples),
                required=settings.recalibration_min_samples,
            )
            return TrainingResult(
                weights=None,
                samples=len(samples),
                positives=sum(s.label for s in samples),
                log_loss=0.0,
                trained=False,
                reason="insufficient_samples",
            )

        positives = sum(s.label for s in samples)
        if positives == 0 or positives == len(samples):
            # A single-class dataset teaches nothing; keep the previous weights.
            logger.info("recalibration_skipped_single_class", positives=positives)
            return TrainingResult(
                weights=None,
                samples=len(samples),
                positives=positives,
                log_loss=0.0,
                trained=False,
                reason="single_class",
            )

        train_set, holdout = _split(samples)

        # Gradient descent is pure Python and O(epochs * samples); off the
        # request path, but still on the API's event loop. Hand it to a thread
        # so a large training round cannot stall live requests.
        weights, _train_loss = await asyncio.to_thread(_fit_logistic, train_set)

        # Hysteresis: judge challenger and incumbent on the same held-out rows.
        # Ranking only moves when the new weights are measurably better.
        challenger_loss = _evaluate(weights, holdout)
        incumbent = await load_active_weights(self.db)
        incumbent_loss = _evaluate(incumbent, holdout) if incumbent is not None else None

        margin = settings.recalibration_promotion_margin
        promote = incumbent_loss is None or challenger_loss <= incumbent_loss - margin

        await self._persist_priors(doc_stats, len(samples), positives)
        stored = await self._persist_weights(
            weights, samples, positives, challenger_loss, promote=promote
        )

        logger.info(
            "recalibration_trained",
            version=stored.version,
            samples=len(samples),
            positives=positives,
            holdout_loss=round(challenger_loss, 4),
            incumbent_loss=(None if incumbent_loss is None else round(incumbent_loss, 4)),
            promoted=promote,
        )
        return TrainingResult(
            weights=stored_to_weights(stored),
            samples=len(samples),
            positives=positives,
            log_loss=challenger_loss,
            trained=True,
            reason="" if promote else "not_better_than_incumbent",
            promoted=promote,
            holdout_loss=challenger_loss,
            incumbent_loss=incumbent_loss,
        )

    async def _collect(
        self,
    ) -> tuple[list[TrainingSample], dict[object, tuple[int, int]]]:
        """Build the labelled dataset from completed runs.

        A retrieval is positive when at least one claim's causal edge points at
        it — i.e. the measurement layer found it actually contributed.
        """
        rows = (
            (
                await self.db.execute(
                    select(AttributionRetrieval)
                    .join(AttributionRun, AttributionRun.id == AttributionRetrieval.run_id)
                    .where(AttributionRun.status == "completed")
                )
            )
            .scalars()
            .all()
        )
        if not rows:
            return [], {}

        contributing = set(
            (
                await self.db.execute(
                    select(AttributionEdge.retrieval_id)
                    .where(AttributionEdge.causal_score > 0)
                    .distinct()
                )
            )
            .scalars()
            .all()
        )

        # Document priors are computed from the same labels, then fed back in as
        # a feature. Using the current round's rates keeps training self
        # consistent; the shrinkage below stops thin evidence dominating.
        doc_stats: dict[object, tuple[int, int]] = {}
        for row in rows:
            if row.document_id is None:
                continue
            seen, hit = doc_stats.get(row.document_id, (0, 0))
            doc_stats[row.document_id] = (
                seen + 1,
                hit + (1 if row.id in contributing else 0),
            )

        global_rate = sum(1 for r in rows if r.id in contributing) / len(rows) if rows else 0.0

        samples = [
            TrainingSample(
                vector_score=row.vector_score,
                keyword_score=row.keyword_score,
                hybrid_score=row.hybrid_score,
                rank=row.rank,
                document_prior=_shrunk_rate(*doc_stats.get(row.document_id, (0, 0)), global_rate),
                label=1 if row.id in contributing else 0,
            )
            for row in rows
        ]
        return samples, doc_stats

    async def _persist_priors(
        self, doc_stats: dict[object, tuple[int, int]], total: int, positives: int
    ) -> None:
        global_rate = positives / total if total else 0.0
        for document_id, (seen, hit) in doc_stats.items():
            usefulness = _shrunk_rate(seen, hit, global_rate)
            existing = (
                await self.db.execute(
                    select(RetrievalDocumentPrior).where(
                        RetrievalDocumentPrior.document_id == document_id
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                self.db.add(
                    RetrievalDocumentPrior(
                        document_id=document_id,
                        usefulness=usefulness,
                        sample_count=seen,
                        contributed_count=hit,
                    )
                )
            else:
                existing.usefulness = usefulness
                existing.sample_count = seen
                existing.contributed_count = hit
        await self.db.flush()

    async def _persist_weights(
        self,
        weights: RankerWeights,
        samples: list[TrainingSample],
        positives: int,
        loss: float,
        *,
        promote: bool,
    ) -> RetrievalWeightSet:
        """Store a new version, activating it only when it earned promotion.

        A non-promoted set is still persisted: the history of what was tried
        and rejected is what makes a later regression diagnosable.
        """
        current_max = (await self.db.execute(select(func.max(RetrievalWeightSet.version)))).scalar()
        next_version = int(current_max or 0) + 1

        if promote:
            await self.db.execute(
                update(RetrievalWeightSet)
                .where(RetrievalWeightSet.active.is_(True))
                .values(active=False)
            )

        row = RetrievalWeightSet(
            version=next_version,
            w_vector=weights.w_vector,
            w_keyword=weights.w_keyword,
            w_hybrid=weights.w_hybrid,
            w_rank=weights.w_rank,
            w_prior=weights.w_prior,
            bias=weights.bias,
            trained_on_samples=len(samples),
            positive_samples=positives,
            log_loss=loss,
            active=promote,
            trained_at=datetime.now(UTC),
        )
        self.db.add(row)
        await self.db.flush()
        return row


async def load_active_weights(db: AsyncSession) -> RankerWeights | None:
    """Return the active weight set, or ``None`` when never trained."""
    row = (
        await db.execute(
            select(RetrievalWeightSet)
            .where(RetrievalWeightSet.active.is_(True))
            .order_by(RetrievalWeightSet.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return stored_to_weights(row) if row is not None else None


async def load_document_priors(db: AsyncSession) -> dict[object, float]:
    """Return ``{document_id: usefulness}`` for every measured document."""
    rows = (await db.execute(select(RetrievalDocumentPrior))).scalars().all()
    return {row.document_id: row.usefulness for row in rows}


def stored_to_weights(row: RetrievalWeightSet) -> RankerWeights:
    return RankerWeights(
        version=row.version,
        w_vector=row.w_vector,
        w_keyword=row.w_keyword,
        w_hybrid=row.w_hybrid,
        w_rank=row.w_rank,
        w_prior=row.w_prior,
        bias=row.bias,
    )


# --------------------------------------------------------------------- helpers


def _fit_logistic(samples: list[TrainingSample]) -> tuple[RankerWeights, float]:
    """Batch gradient descent on the logistic loss. Returns weights and loss."""
    w = [0.0] * 5
    bias = 0.0
    n = len(samples)
    features = [
        (
            s.vector_score,
            s.keyword_score,
            s.hybrid_score,
            _rank_feature(s.rank),
            s.document_prior,
        )
        for s in samples
    ]
    labels = [float(s.label) for s in samples]

    for _ in range(_EPOCHS):
        grad = [0.0] * 5
        grad_bias = 0.0
        for x, y in zip(features, labels, strict=True):
            z = sum(wi * xi for wi, xi in zip(w, x, strict=True)) + bias
            error = _sigmoid(z) - y
            for i in range(5):
                grad[i] += error * x[i]
            grad_bias += error
        for i in range(5):
            w[i] -= _LEARNING_RATE * (grad[i] / n + _L2 * w[i])
        bias -= _LEARNING_RATE * (grad_bias / n)

    loss = 0.0
    for x, y in zip(features, labels, strict=True):
        z = sum(wi * xi for wi, xi in zip(w, x, strict=True)) + bias
        p = min(max(_sigmoid(z), 1e-9), 1 - 1e-9)
        loss -= y * math.log(p) + (1 - y) * math.log(1 - p)
    loss /= n

    return (
        RankerWeights(
            version=0,
            w_vector=w[0],
            w_keyword=w[1],
            w_hybrid=w[2],
            w_rank=w[3],
            w_prior=w[4],
            bias=bias,
        ),
        loss,
    )


def _split(
    samples: list[TrainingSample],
) -> tuple[list[TrainingSample], list[TrainingSample]]:
    """Deterministic train/holdout split. Returns ``(train, holdout)``.

    Deterministic rather than random so a promotion decision is reproducible:
    the same measurements must always yield the same verdict.
    """
    holdout = samples[::_HOLDOUT_EVERY]
    train = [s for i, s in enumerate(samples) if i % _HOLDOUT_EVERY != 0]
    if len(holdout) < _MIN_SPLIT or len(train) < _MIN_SPLIT:
        return samples, samples
    return train, holdout


def _evaluate(weights: RankerWeights, samples: list[TrainingSample]) -> float:
    """Mean logistic loss of ``weights`` over ``samples``. Lower is better."""
    if not samples:
        return 0.0
    total = 0.0
    for s in samples:
        p = weights.score(
            vector_score=s.vector_score,
            keyword_score=s.keyword_score,
            hybrid_score=s.hybrid_score,
            rank=s.rank,
            document_prior=s.document_prior,
        )
        p = min(max(p, 1e-9), 1 - 1e-9)
        total -= s.label * math.log(p) + (1 - s.label) * math.log(1 - p)
    return total / len(samples)


def _shrunk_rate(seen: int, hit: int, global_rate: float) -> float:
    """Empirical-Bayes shrinkage of a document's contribution rate."""
    if seen <= 0:
        return global_rate
    return (hit + _PRIOR_SHRINKAGE * global_rate) / (seen + _PRIOR_SHRINKAGE)


def _rank_feature(rank: int) -> float:
    """Rank as a decaying feature: 1.0 at the top, falling off with depth."""
    return 1.0 / (1.0 + max(rank, 0))


def _sigmoid(z: float) -> float:
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    exp_z = math.exp(z)
    return exp_z / (1.0 + exp_z)
