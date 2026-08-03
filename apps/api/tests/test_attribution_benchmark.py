"""Phase 6 Milestone 4 — does recalibration actually improve retrieval?

The load-bearing test is `test_benchmark_shows_improvement_when_weights_fix
_the_ranking`: runs are seeded so the causal evidence sits below the fold under
the original vector-led order, and weights that trust keyword evidence should
lift it. If the benchmark cannot detect that, it cannot detect anything.

The counterpart test matters just as much — a benchmark that only ever reports
improvement is a thermometer that only reads "warm".
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.attribution.benchmark import run_benchmark
from app.models.attribution import (
    AttributionClaim,
    AttributionEdge,
    AttributionRetrieval,
    AttributionRun,
)
from app.models.recalibration import RetrievalWeightSet
from app.models.user import User, UserRole


async def _seed_run(db, outcomes: list[tuple[float, float, bool]]) -> None:
    """Completed run whose retrievals carry (vector, keyword, contributed)."""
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

    for rank, (vector, keyword, contributed) in enumerate(outcomes):
        row = AttributionRetrieval(
            run_id=run.id,
            chunk_id=uuid.uuid4(),
            document_id=uuid.uuid4(),
            source="document",
            rank=rank,
            vector_score=vector,
            keyword_score=keyword,
            hybrid_score=(vector + keyword) / 2,
            content=f"chunk {rank}",
            document_title=f"doc{rank}.txt",
        )
        db.add(row)
        await db.flush()
        if contributed:
            db.add(
                AttributionEdge(
                    claim_id=claim.id,
                    retrieval_id=row.id,
                    rank=0,
                    causal_score=0.8,
                    necessity=0.5,
                    sufficiency=0.6,
                )
            )
    await db.flush()


async def _activate_weights(db, **kwargs) -> None:
    db.add(
        RetrievalWeightSet(
            version=1,
            w_vector=kwargs.get("w_vector", 0.0),
            w_keyword=kwargs.get("w_keyword", 0.0),
            w_hybrid=kwargs.get("w_hybrid", 0.0),
            w_rank=kwargs.get("w_rank", 0.0),
            w_prior=kwargs.get("w_prior", 0.0),
            bias=kwargs.get("bias", 0.0),
            trained_on_samples=100,
            positive_samples=50,
            log_loss=0.2,
            active=True,
        )
    )
    await db.flush()


# The causal chunk is last under a vector-led original ranking.
BURIED_CAUSAL = [
    (0.95, 0.05, False),
    (0.90, 0.05, False),
    (0.10, 0.95, True),
]


@pytest.mark.asyncio
async def test_benchmark_is_honest_when_nothing_is_trained(db_session) -> None:
    """An untrained system must report parity, not a fabricated win."""
    await _seed_run(db_session, BURIED_CAUSAL)

    report = await run_benchmark(db_session, top_k=1)

    assert report.applied is False
    assert report.precision_delta == 0.0
    assert report.mrr_delta == 0.0
    assert report.runs_improved == 0
    assert any("No weight set is active" in note for note in report.notes)


@pytest.mark.asyncio
async def test_benchmark_shows_improvement_when_weights_fix_the_ranking(
    db_session,
) -> None:
    """The number Phase 6 exists to move."""
    await _seed_run(db_session, BURIED_CAUSAL)
    await _seed_run(db_session, BURIED_CAUSAL)
    # Weights that have learned keyword evidence predicts causation.
    await _activate_weights(db_session, w_vector=-2.0, w_keyword=4.0, bias=-1.0)

    report = await run_benchmark(db_session, top_k=1)

    assert report.applied is True
    assert report.runs_evaluated == 2
    assert report.contributors_total == 2

    # Baseline never had the causal chunk at rank 0; recalibrated always does.
    assert report.baseline.mrr < report.recalibrated.mrr
    assert report.precision_delta > 0
    assert report.recalibrated.mean_contributor_rank < report.baseline.mean_contributor_rank
    assert report.runs_improved == 2
    assert report.runs_regressed == 0


@pytest.mark.asyncio
async def test_benchmark_reports_a_regression(db_session) -> None:
    """A benchmark that cannot report bad news is not a benchmark."""
    # Causal chunk starts at the top, where a vector-led ranker will bury it.
    await _seed_run(db_session, [(0.10, 0.95, True), (0.95, 0.05, False)])
    await _activate_weights(db_session, w_vector=4.0, w_keyword=-2.0, bias=-1.0)

    report = await run_benchmark(db_session, top_k=1)

    assert report.runs_regressed == 1
    assert report.runs_improved == 0
    assert report.precision_delta < 0
    assert report.mrr_delta < 0


@pytest.mark.asyncio
async def test_runs_without_causal_edges_are_skipped_not_counted(db_session) -> None:
    """Unscoreable runs must not dilute the averages."""
    await _seed_run(db_session, BURIED_CAUSAL)
    await _seed_run(db_session, [(0.9, 0.9, False), (0.2, 0.2, False)])
    await _activate_weights(db_session, w_keyword=4.0, bias=-1.0)

    report = await run_benchmark(db_session, top_k=1)

    assert report.runs_evaluated == 1
    assert report.runs_skipped == 1


# ---------------------------------------------------------------- endpoint


async def _register(client, email: str) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "SuperSecret-123", "full_name": "Test User"},
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.mark.asyncio
async def test_benchmark_endpoint_is_admin_only(client) -> None:
    headers = await _register(client, "bench.researcher@example.com")
    response = await client.get("/api/v1/attribution/recalibration/benchmark", headers=headers)
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_benchmark_endpoint_returns_before_and_after(client, db_session) -> None:
    headers = await _register(client, "bench.admin@example.com")
    user = (
        await db_session.execute(select(User).where(User.email == "bench.admin@example.com"))
    ).scalar_one()
    user.role = UserRole.ADMIN
    await db_session.flush()

    await _seed_run(db_session, BURIED_CAUSAL)
    await _activate_weights(db_session, w_vector=-2.0, w_keyword=4.0, bias=-1.0)

    response = await client.get(
        "/api/v1/attribution/recalibration/benchmark?top_k=1", headers=headers
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["applied"] is True
    assert body["weights_version"] == 1
    assert body["runs_evaluated"] == 1
    assert body["precision_delta"] > 0
    assert body["baseline"]["mrr"] < body["recalibrated"]["mrr"]
