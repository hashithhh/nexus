"""Phase 6 Milestone 3 — reasoning chain replay.

Replay exists to answer one question about a past turn: given what the ranker
has learned since, would the evidence that actually caused the answer have
ranked higher? The load-bearing test is
`test_replay_lifts_the_chunk_that_actually_caused_the_claim` — the causal chunk
is deliberately buried at the bottom of the original ranking, and replay under
learned weights must pull it into the top k.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.attribution.recalibration import RankerWeights
from app.attribution.replay import replay_retrievals
from app.models.attribution import (
    AttributionClaim,
    AttributionEdge,
    AttributionRetrieval,
    AttributionRun,
)
from app.models.user import User


async def _seed_run(
    db,
    outcomes: list[tuple[float, float, bool]],
    *,
    user_id: uuid.UUID | None = None,
    message_id: uuid.UUID | None = None,
) -> tuple[AttributionRun, list[AttributionRetrieval], set]:
    """Completed run whose retrievals carry (vector, keyword, contributed)."""
    run = AttributionRun(
        message_id=message_id or uuid.uuid4(),
        user_id=user_id,
        query="what is the efficiency?",
        answer="It reaches 24 percent.",
        route="documents",
        status="completed",
        run_metadata={},
    )
    db.add(run)
    await db.flush()

    claim = AttributionClaim(
        run_id=run.id,
        claim_index=0,
        text="It reaches 24 percent.",
        char_start=0,
        char_end=22,
        support_score=0.9,
        supported=True,
    )
    db.add(claim)
    await db.flush()

    rows: list[AttributionRetrieval] = []
    contributing: set = set()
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
            content=f"chunk {rank} about panels",
            document_title=f"doc{rank}.txt",
        )
        db.add(row)
        await db.flush()
        rows.append(row)
        if contributed:
            contributing.add(row.id)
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
    return run, rows, contributing


# ------------------------------------------------------------ pure replay


@pytest.mark.asyncio
async def test_replay_is_a_no_op_when_nothing_has_been_trained(db_session) -> None:
    """A cold system must replay to itself, not error and not reorder."""
    _run, rows, contributing = await _seed_run(
        db_session, [(0.9, 0.9, False), (0.2, 0.8, True), (0.1, 0.1, False)]
    )

    result = replay_retrievals(rows, contributing, weights=None, priors={}, blend_weight=0.5)

    assert result.applied is False
    assert result.changed is False
    assert all(entry.rank_delta == 0 for entry in result.entries)
    assert result.improvement == 0


@pytest.mark.asyncio
async def test_replay_lifts_the_chunk_that_actually_caused_the_claim(db_session) -> None:
    """The whole point of the loop, stated as a test.

    Keyword score is what predicted causation here, but the original ranking
    was vector-led, so the causal chunk sat last. Weights that have learned to
    trust keyword evidence must pull it into the top k.
    """
    # rank 0 and 1 look good to a vector-led ranker but contributed nothing;
    # rank 2 is the one that actually caused the claim.
    _run, rows, contributing = await _seed_run(
        db_session,
        [(0.95, 0.05, False), (0.90, 0.05, False), (0.10, 0.95, True)],
    )
    keyword_led = RankerWeights(
        version=7, w_vector=-2.0, w_keyword=4.0, w_hybrid=0.0, w_rank=0.0, bias=-1.0
    )

    result = replay_retrievals(
        rows, contributing, weights=keyword_led, priors={}, blend_weight=1.0, top_k=1
    )

    assert result.applied is True
    assert result.weights_version == 7
    assert result.changed is True

    causal = next(e for e in result.entries if e.contributed)
    assert causal.original_rank == 2
    assert causal.replayed_rank == 0, "the chunk that caused the answer now ranks first"
    assert causal.rank_delta == 2

    assert result.contributors_in_top_k_before == 0
    assert result.contributors_in_top_k_after == 1
    assert result.improvement == 1


@pytest.mark.asyncio
async def test_replay_reports_a_regression_as_negative_improvement(db_session) -> None:
    """A ranker that buries the causal chunk must be legible as a regression."""
    _run, rows, contributing = await _seed_run(
        db_session,
        [(0.10, 0.95, True), (0.95, 0.05, False), (0.90, 0.05, False)],
    )
    # Weights that trust vector similarity — exactly backwards here.
    vector_led = RankerWeights(
        version=3, w_vector=4.0, w_keyword=-2.0, w_hybrid=0.0, w_rank=0.0, bias=-1.0
    )

    result = replay_retrievals(
        rows, contributing, weights=vector_led, priors={}, blend_weight=1.0, top_k=1
    )

    assert result.contributors_in_top_k_before == 1
    assert result.contributors_in_top_k_after == 0
    assert result.improvement == -1


# ---------------------------------------------------------------- endpoint


async def _register(client, email: str) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "SuperSecret-123", "full_name": "Test User"},
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.mark.asyncio
async def test_replay_endpoint_returns_the_diff(client, db_session) -> None:
    headers = await _register(client, "replay.owner@example.com")
    user = (
        await db_session.execute(select(User).where(User.email == "replay.owner@example.com"))
    ).scalar_one()
    message_id = uuid.uuid4()
    await _seed_run(
        db_session,
        [(0.9, 0.1, False), (0.1, 0.9, True)],
        user_id=user.id,
        message_id=message_id,
    )

    response = await client.post(f"/api/v1/attribution/{message_id}/replay", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["message_id"] == str(message_id)
    assert body["contributors_total"] == 1
    assert len(body["entries"]) == 2
    # Untrained system: replay is the identity, and says so.
    assert body["applied"] is False
    assert body["changed"] is False
    assert body["entries"][0]["original_rank"] == 0


@pytest.mark.asyncio
async def test_replay_is_owner_scoped(client, db_session) -> None:
    """Another user's turn replays as absent, not forbidden."""
    await _register(client, "replay.a@example.com")
    outsider = await _register(client, "replay.b@example.com")
    owner = (
        await db_session.execute(select(User).where(User.email == "replay.a@example.com"))
    ).scalar_one()
    message_id = uuid.uuid4()
    await _seed_run(db_session, [(0.9, 0.1, True)], user_id=owner.id, message_id=message_id)

    response = await client.post(f"/api/v1/attribution/{message_id}/replay", headers=outsider)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_replay_requires_authentication(client) -> None:
    response = await client.post(f"/api/v1/attribution/{uuid.uuid4()}/replay")
    assert response.status_code == 401
