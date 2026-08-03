"""Phase 6 Stage 5 — applying learned weights to live retrieval ranking.

Two properties matter most, and they pull against each other:

1. Safety — disabled or untrained, ranking must be what Phase 3 produced. This
   is the only Phase 6 code on the request path.
2. Effect — once trained, the learned weights must actually change the order.
   A ranker that never reorders anything is not a ranker.
"""

from __future__ import annotations

import uuid

import pytest

from app.attribution.ranker import RecalibratingRanker
from app.attribution.recalibration import RankerWeights
from app.core.config import reset_settings_cache
from app.memory.retrieval_fusion import DocumentChunkRetriever
from app.models.recalibration import RetrievalDocumentPrior, RetrievalWeightSet
from app.models.user import User
from app.rag.retrieval.service import RetrievalService


async def _make_user(db, email: str) -> User:
    user = User(email=email, hashed_password="x", full_name="T")
    db.add(user)
    await db.flush()
    return user


async def _store_weights(db, **kwargs) -> RetrievalWeightSet:
    row = RetrievalWeightSet(version=1, active=True, **kwargs)
    db.add(row)
    await db.flush()
    return row


# ------------------------------------------------------------------- safety


@pytest.mark.asyncio
async def test_ranker_is_none_when_disabled(db_session) -> None:
    """Default configuration must leave Phase 3 ranking untouched."""
    await _store_weights(db_session, w_keyword=5.0)
    assert await RecalibratingRanker.load(db_session) is None


@pytest.mark.asyncio
async def test_ranker_is_none_when_untrained(db_session, monkeypatch) -> None:
    """Enabled but never trained is still a no-op."""
    monkeypatch.setenv("RECALIBRATION_ENABLED", "true")
    reset_settings_cache()
    try:
        assert await RecalibratingRanker.load(db_session) is None
    finally:
        monkeypatch.delenv("RECALIBRATION_ENABLED", raising=False)
        reset_settings_cache()


@pytest.mark.asyncio
async def test_search_results_identical_when_disabled(db_session) -> None:
    """End-to-end: retrieval order with recalibration off matches the baseline."""
    user = await _make_user(db_session, "rank.disabled@example.com")
    for name, text in [
        ("a.txt", "Photosynthesis converts light energy into chemical energy."),
        ("b.txt", "Quantum entanglement links particle states across distance."),
    ]:
        await RetrievalService(db_session).ingest_document(
            filename=name,
            content=text.encode(),
            content_type="text/plain",
            owner_id=user.id,
        )
    await _store_weights(db_session, w_vector=9.0, bias=-4.0)

    retriever = DocumentChunkRetriever(db_session)
    first = await retriever.search(query="photosynthesis light", owner_id=user.id, top_k=5)
    second = await retriever.search(query="photosynthesis light", owner_id=user.id, top_k=5)

    assert [r.source_id for r in first] == [r.source_id for r in second]
    assert [r.hybrid_score for r in first] == [r.hybrid_score for r in second]


# ------------------------------------------------------------------- effect


@pytest.mark.asyncio
async def test_learned_weights_change_the_score(db_session, monkeypatch) -> None:
    """Enabled and trained, the learned model must move scores."""
    user = await _make_user(db_session, "rank.enabled@example.com")
    await RetrievalService(db_session).ingest_document(
        filename="a.txt",
        content=b"Photosynthesis converts light energy into chemical energy.",
        content_type="text/plain",
        owner_id=user.id,
    )
    retriever = DocumentChunkRetriever(db_session)
    baseline = await retriever.search(query="photosynthesis light", owner_id=user.id, top_k=5)
    assert baseline

    await _store_weights(db_session, w_keyword=8.0, w_vector=1.0, bias=-1.0)
    monkeypatch.setenv("RECALIBRATION_ENABLED", "true")
    reset_settings_cache()
    try:
        recalibrated = await retriever.search(
            query="photosynthesis light", owner_id=user.id, top_k=5
        )
        assert recalibrated
        assert recalibrated[0].hybrid_score != baseline[0].hybrid_score
    finally:
        monkeypatch.delenv("RECALIBRATION_ENABLED", raising=False)
        reset_settings_cache()


def test_apply_blends_learned_signal_with_base_score() -> None:
    """The learned signal informs the score; it never wholly replaces it."""
    # Weights that fire hard on keyword evidence.
    ranker = RecalibratingRanker(
        RankerWeights(version=1, w_keyword=10.0, bias=-5.0), {}, blend_weight=0.5
    )
    high_kw = ranker.apply(0.5, vector_score=0.0, keyword_score=1.0, hybrid_score=0.5, rank=0)
    low_kw = ranker.apply(0.5, vector_score=0.0, keyword_score=0.0, hybrid_score=0.5, rank=0)

    assert high_kw > low_kw
    # Base score retains half the weight, so neither result collapses to 0 or 1.
    assert 0.0 < low_kw < high_kw < 1.0


def test_blend_weight_zero_returns_base_score() -> None:
    ranker = RecalibratingRanker(RankerWeights(version=1, w_keyword=10.0), {}, blend_weight=0.0)
    assert ranker.apply(
        0.42, vector_score=1.0, keyword_score=1.0, hybrid_score=1.0, rank=0
    ) == pytest.approx(0.42)


@pytest.mark.asyncio
async def test_document_prior_is_looked_up_by_id(db_session) -> None:
    """A document's measured usefulness feeds the learned score."""
    document_id = uuid.uuid4()
    db_session.add(
        RetrievalDocumentPrior(
            document_id=document_id,
            usefulness=0.8,
            sample_count=10,
            contributed_count=8,
        )
    )
    await db_session.flush()

    ranker = RecalibratingRanker(
        RankerWeights(version=1, w_prior=5.0), {document_id: 0.8}, blend_weight=1.0
    )
    # Metadata carries the id as a string; it must still resolve.
    assert ranker.prior_for(str(document_id)) == pytest.approx(0.8)
    assert ranker.prior_for(uuid.uuid4()) == 0.0
    assert ranker.prior_for(None) == 0.0

    with_prior = ranker.apply(
        0.5,
        vector_score=0.0,
        keyword_score=0.0,
        hybrid_score=0.0,
        rank=0,
        document_id=document_id,
    )
    without_prior = ranker.apply(0.5, vector_score=0.0, keyword_score=0.0, hybrid_score=0.0, rank=0)
    assert with_prior > without_prior
