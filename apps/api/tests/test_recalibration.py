"""Phase 6 Stage 4 — recalibration learner.

The load-bearing test is `test_learner_prefers_the_feature_that_predicted
_contribution`: the synthetic data is built so keyword score, not vector score,
predicts which chunks actually contributed. A static ranker cannot notice that.
The learner must, and must express it as a larger keyword weight.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.attribution.recalibration import (
    RankerWeights,
    RecalibrationLearner,
    load_active_weights,
    load_document_priors,
)
from app.core.config import reset_settings_cache
from app.models.attribution import (
    AttributionClaim,
    AttributionEdge,
    AttributionRetrieval,
    AttributionRun,
)
from app.models.recalibration import RetrievalWeightSet


async def _run_with_outcomes(
    db,
    outcomes: list[tuple[float, float, bool]],
    *,
    document_id: uuid.UUID | None = None,
) -> AttributionRun:
    """Create a completed run whose retrievals have the given (vec, kw, hit)."""
    run = AttributionRun(
        message_id=uuid.uuid4(),
        user_id=None,
        query="q",
        answer="a",
        route="documents",
        status="completed",
        run_metadata={},
    )
    db.add(run)
    await db.flush()

    claim_id = None
    for rank, (vector, keyword, contributed) in enumerate(outcomes):
        retrieval = AttributionRetrieval(
            run_id=run.id,
            chunk_id=uuid.uuid4(),
            document_id=document_id or uuid.uuid4(),
            source="document",
            rank=rank,
            vector_score=vector,
            keyword_score=keyword,
            hybrid_score=(vector + keyword) / 2,
            content=f"chunk {rank}",
            document_title="doc.txt",
        )
        db.add(retrieval)
        await db.flush()

        if contributed:
            if claim_id is None:
                claim = AttributionClaim(
                    run_id=run.id,
                    claim_index=0,
                    text="a claim",
                    char_start=0,
                    char_end=7,
                    support_score=0.9,
                    supported=True,
                )
                db.add(claim)
                await db.flush()
                claim_id = claim.id
            db.add(
                AttributionEdge(
                    claim_id=claim_id,
                    retrieval_id=retrieval.id,
                    rank=0,
                    causal_score=0.8,
                    necessity=0.5,
                    sufficiency=0.6,
                )
            )
    await db.flush()
    return run


@pytest.mark.asyncio
async def test_learner_declines_to_train_on_insufficient_data(db_session) -> None:
    """Early noise must never reshape ranking."""
    await _run_with_outcomes(db_session, [(0.9, 0.9, True), (0.1, 0.1, False)])

    result = await RecalibrationLearner(db_session).train()

    assert result.trained is False
    assert result.reason == "insufficient_samples"
    assert await load_active_weights(db_session) is None


@pytest.mark.asyncio
async def test_learner_declines_when_every_sample_is_one_class(db_session, monkeypatch) -> None:
    monkeypatch.setenv("RECALIBRATION_MIN_SAMPLES", "4")
    reset_settings_cache()
    try:
        await _run_with_outcomes(
            db_session,
            [(0.9, 0.9, True), (0.8, 0.8, True), (0.7, 0.7, True), (0.6, 0.6, True)],
        )
        result = await RecalibrationLearner(db_session).train()

        assert result.trained is False
        assert result.reason == "single_class"
    finally:
        monkeypatch.delenv("RECALIBRATION_MIN_SAMPLES", raising=False)
        reset_settings_cache()


@pytest.mark.asyncio
async def test_learner_prefers_the_feature_that_predicted_contribution(
    db_session, monkeypatch
) -> None:
    """Keyword score predicts contribution here; vector score is pure noise."""
    monkeypatch.setenv("RECALIBRATION_MIN_SAMPLES", "8")
    reset_settings_cache()
    try:
        # High keyword => contributed. Vector score is deliberately anti
        # correlated so a similarity-only ranker would get this backwards.
        outcomes = []
        for _ in range(6):
            outcomes.append((0.1, 0.9, True))
            outcomes.append((0.9, 0.1, False))
        await _run_with_outcomes(db_session, outcomes)

        result = await RecalibrationLearner(db_session).train()

        assert result.trained is True
        assert result.samples == 12
        assert result.positives == 6
        weights = result.weights
        assert weights is not None
        # The learner must discover that keyword evidence, not vector
        # similarity, is what actually predicted a causal contribution.
        assert weights.w_keyword > weights.w_vector

        # A high-keyword candidate now outscores a high-vector one.
        kw_heavy = weights.score(
            vector_score=0.1,
            keyword_score=0.9,
            hybrid_score=0.5,
            rank=0,
            document_prior=0.5,
        )
        vec_heavy = weights.score(
            vector_score=0.9,
            keyword_score=0.1,
            hybrid_score=0.5,
            rank=0,
            document_prior=0.5,
        )
        assert kw_heavy > vec_heavy
    finally:
        monkeypatch.delenv("RECALIBRATION_MIN_SAMPLES", raising=False)
        reset_settings_cache()


@pytest.mark.asyncio
async def test_training_versions_weights_and_keeps_one_active(db_session, monkeypatch) -> None:
    monkeypatch.setenv("RECALIBRATION_MIN_SAMPLES", "4")
    reset_settings_cache()
    try:
        await _run_with_outcomes(
            db_session,
            [(0.9, 0.9, True), (0.1, 0.1, False), (0.8, 0.7, True), (0.2, 0.1, False)],
        )
        learner = RecalibrationLearner(db_session)

        first = await learner.train()
        second = await learner.train()

        assert first.trained and second.trained
        assert second.weights.version == first.weights.version + 1

        rows = (await db_session.execute(select(RetrievalWeightSet))).scalars().all()
        active = [r for r in rows if r.active]
        assert len(rows) == 2, "every attempt is kept, promoted or not"
        assert len(active) == 1, "exactly one weight set may be active"

        # Hysteresis: retraining on unchanged data produces an equally good
        # challenger, which is not *better*, so live ranking must not move.
        assert first.promoted is True
        assert second.promoted is False
        assert second.reason == "not_better_than_incumbent"
        assert active[0].version == first.weights.version

        loaded = await load_active_weights(db_session)
        assert loaded.version == first.weights.version
    finally:
        monkeypatch.delenv("RECALIBRATION_MIN_SAMPLES", raising=False)
        reset_settings_cache()


@pytest.mark.asyncio
async def test_document_priors_are_shrunk_toward_the_global_rate(db_session, monkeypatch) -> None:
    """A document with thin evidence must not swing to an extreme."""
    monkeypatch.setenv("RECALIBRATION_MIN_SAMPLES", "4")
    reset_settings_cache()
    try:
        useful_doc = uuid.uuid4()
        await _run_with_outcomes(
            db_session,
            [(0.9, 0.9, True), (0.8, 0.8, True)],
            document_id=useful_doc,
        )
        await _run_with_outcomes(db_session, [(0.2, 0.2, False), (0.1, 0.1, False)])

        await RecalibrationLearner(db_session).train()
        priors = await load_document_priors(db_session)

        assert useful_doc in priors
        # Every observation of this document contributed, but with only two
        # samples the prior stays well short of 1.0.
        assert 0.0 < priors[useful_doc] < 1.0
    finally:
        monkeypatch.delenv("RECALIBRATION_MIN_SAMPLES", raising=False)
        reset_settings_cache()


def test_untrained_weights_are_neutral() -> None:
    """A zeroed weight set scores every candidate identically."""
    neutral = RankerWeights(version=0)
    a = neutral.score(
        vector_score=0.9, keyword_score=0.9, hybrid_score=0.9, rank=0, document_prior=0.9
    )
    b = neutral.score(
        vector_score=0.1, keyword_score=0.1, hybrid_score=0.1, rank=5, document_prior=0.1
    )
    assert a == pytest.approx(b)


async def _seed_signal_then_reversal(db) -> None:
    """Train-worthy data whose predictive signal later reverses.

    First a clean "high keyword => contributed" block, then a larger block
    where the opposite holds. Weights fit before the reversal score badly on
    the combined set, so the second round produces a genuinely better model.
    """
    clean = []
    for _ in range(6):
        clean.append((0.1, 0.9, True))
        clean.append((0.9, 0.1, False))
    await _run_with_outcomes(db, clean)


@pytest.mark.asyncio
async def test_a_better_challenger_is_promoted(db_session, monkeypatch) -> None:
    """Hysteresis must resist noise without freezing ranking forever."""
    monkeypatch.setenv("RECALIBRATION_MIN_SAMPLES", "8")
    reset_settings_cache()
    try:
        await _seed_signal_then_reversal(db_session)
        learner = RecalibrationLearner(db_session)
        first = await learner.train()
        assert first.promoted is True

        # The world changes: the earlier signal reverses, and dominates.
        reversed_signal = []
        for _ in range(12):
            reversed_signal.append((0.9, 0.9, False))
            reversed_signal.append((0.1, 0.1, True))
        await _run_with_outcomes(db_session, reversed_signal)

        second = await learner.train()

        assert second.incumbent_loss is not None
        assert second.holdout_loss < second.incumbent_loss, "challenger really is better"
        assert second.promoted is True
        live = await load_active_weights(db_session)
        assert live.version == second.weights.version
    finally:
        monkeypatch.delenv("RECALIBRATION_MIN_SAMPLES", raising=False)
        reset_settings_cache()


@pytest.mark.asyncio
async def test_a_challenger_that_misses_the_margin_is_rejected(db_session, monkeypatch) -> None:
    """The margin is the knob: better-but-not-by-enough must not go live.

    Same data as the promotion test, so the only difference is the margin —
    which isolates the guard itself rather than any property of the data.
    """
    monkeypatch.setenv("RECALIBRATION_MIN_SAMPLES", "8")
    monkeypatch.setenv("RECALIBRATION_PROMOTION_MARGIN", "10.0")
    reset_settings_cache()
    try:
        await _seed_signal_then_reversal(db_session)
        learner = RecalibrationLearner(db_session)
        first = await learner.train()
        assert first.promoted is True, "no incumbent to beat"
        incumbent_version = first.weights.version

        reversed_signal = []
        for _ in range(12):
            reversed_signal.append((0.9, 0.9, False))
            reversed_signal.append((0.1, 0.1, True))
        await _run_with_outcomes(db_session, reversed_signal)

        second = await learner.train()

        assert second.trained is True, "it did fit weights"
        assert second.holdout_loss < second.incumbent_loss, "and they are better"
        assert second.promoted is False, "but not by the required margin"
        assert second.reason == "not_better_than_incumbent"

        live = await load_active_weights(db_session)
        assert live.version == incumbent_version, "live ranking did not move"
    finally:
        monkeypatch.delenv("RECALIBRATION_MIN_SAMPLES", raising=False)
        monkeypatch.delenv("RECALIBRATION_PROMOTION_MARGIN", raising=False)
        reset_settings_cache()


@pytest.mark.asyncio
async def test_first_round_always_promotes(db_session, monkeypatch) -> None:
    """With no incumbent there is nothing to be worse than."""
    monkeypatch.setenv("RECALIBRATION_MIN_SAMPLES", "4")
    reset_settings_cache()
    try:
        await _run_with_outcomes(
            db_session,
            [(0.9, 0.9, True), (0.1, 0.1, False), (0.8, 0.7, True), (0.2, 0.1, False)],
        )
        result = await RecalibrationLearner(db_session).train()

        assert result.promoted is True
        assert result.incumbent_loss is None
    finally:
        monkeypatch.delenv("RECALIBRATION_MIN_SAMPLES", raising=False)
        reset_settings_cache()
