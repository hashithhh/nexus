"""Apply learned weights to live retrieval ranking.

This is the point where Phase 6 stops observing and starts acting: the weights
fit from measured causal outcomes (:mod:`app.attribution.recalibration`) adjust
the score Phase 3 would otherwise produce from similarity alone.

Deliberately conservative, because unlike the rest of Phase 6 this *is* on the
request path:

* disabled by default (``recalibration_enabled``);
* a no-op when no weight set has been trained, so a cold system ranks exactly
  as it did before;
* blended with the existing score rather than replacing it, so a bad training
  round degrades ranking instead of destroying it;
* loaded once per search (two indexed reads), never per candidate.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.attribution.recalibration import (
    RankerWeights,
    load_active_weights,
    load_document_priors,
)
from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class RecalibratingRanker:
    """Blends a learned contribution probability into a base retrieval score."""

    def __init__(
        self,
        weights: RankerWeights,
        priors: dict[object, float],
        blend_weight: float,
    ) -> None:
        self.weights = weights
        self.priors = priors
        # Clamped: the learned signal may inform ranking, never wholly own it.
        self.blend_weight = max(0.0, min(1.0, blend_weight))

    @classmethod
    async def load(cls, db: AsyncSession) -> RecalibratingRanker | None:
        """Build a ranker from stored state, or ``None`` to keep Phase 3 behaviour.

        Returns ``None`` when recalibration is disabled or nothing has been
        trained yet. Any failure to load also yields ``None`` — ranking must
        survive a broken learner.
        """
        settings = get_settings()
        if not settings.recalibration_enabled:
            return None
        try:
            weights = await load_active_weights(db)
            if weights is None:
                return None
            priors = await load_document_priors(db)
        except Exception as exc:  # ranking must not fail on learner state
            logger.warning("recalibration_load_failed", error=str(exc))
            return None
        return cls(weights, priors, settings.recalibration_blend_weight)

    def apply(
        self,
        base_score: float,
        *,
        vector_score: float,
        keyword_score: float,
        hybrid_score: float,
        rank: int,
        document_id: object = None,
    ) -> float:
        """Return ``base_score`` adjusted by the learned contribution model."""
        learned = self.weights.score(
            vector_score=vector_score,
            keyword_score=keyword_score,
            hybrid_score=hybrid_score,
            rank=rank,
            document_prior=self.prior_for(document_id),
        )
        return (1.0 - self.blend_weight) * base_score + self.blend_weight * learned

    def prior_for(self, document_id: object) -> float:
        """Measured usefulness of a document; 0.0 when never observed."""
        key = _as_uuid(document_id)
        if key is None:
            return 0.0
        return self.priors.get(key, 0.0)


def _as_uuid(value: object) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        return None
