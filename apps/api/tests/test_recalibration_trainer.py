"""Phase 6 Stage 6 — the trigger that closes the learning loop.

The learner is only useful if something runs it. These tests pin the two ways
that happens: a periodic background loop, and an admin-triggered round. The
load-bearing assertions are that a failed round does not kill the loop, and
that the loop is genuinely off when training is disabled — a trainer that dies
silently would leave ranking frozen at Phase 3 with no signal.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.attribution import trainer as trainer_module
from app.attribution.trainer import RecalibrationTrainer, train_once
from app.core.config import reset_settings_cache
from app.models.attribution import (
    AttributionClaim,
    AttributionEdge,
    AttributionRetrieval,
    AttributionRun,
)
from app.models.recalibration import RetrievalWeightSet
from app.models.user import User, UserRole


async def _seed_measured_run(db, outcomes: list[tuple[float, float, bool]]) -> None:
    """Create one completed run whose retrievals have the given (vec, kw, hit)."""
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
            document_id=uuid.uuid4(),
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
        if not contributed:
            continue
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


@contextlib.asynccontextmanager
async def _always_leader(_name: str, **_kwargs):
    """Stand-in for the cluster leader lock that always elects this replica."""
    yield True


@contextlib.asynccontextmanager
async def _never_leader(_name: str, **_kwargs):
    yield False


MIXED_OUTCOMES = [
    (0.9, 0.9, True),
    (0.1, 0.1, False),
    (0.8, 0.7, True),
    (0.2, 0.1, False),
]


# --------------------------------------------------------------- train_once


@pytest.mark.asyncio
async def test_train_once_persists_an_active_weight_set(db_session, engine, monkeypatch) -> None:
    """The loop's unit of work must commit on its own session."""
    monkeypatch.setenv("RECALIBRATION_MIN_SAMPLES", "4")
    reset_settings_cache()
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(trainer_module, "get_session_factory", lambda: factory)
    try:
        await _seed_measured_run(db_session, MIXED_OUTCOMES)
        await db_session.commit()

        result = await train_once()

        assert result.trained is True
        assert result.samples == 4

        # Committed by train_once's own session, so a separate one can read it.
        rows = (await db_session.execute(select(RetrievalWeightSet))).scalars().all()
        assert [r.active for r in rows] == [True]
    finally:
        monkeypatch.delenv("RECALIBRATION_MIN_SAMPLES", raising=False)
        reset_settings_cache()


# ------------------------------------------------------------------- the loop


@pytest.mark.asyncio
async def test_trainer_does_not_start_when_training_is_disabled(monkeypatch) -> None:
    monkeypatch.setenv("RECALIBRATION_TRAINING_ENABLED", "false")
    reset_settings_cache()
    trainer = RecalibrationTrainer()
    try:
        assert trainer.start() is False
        assert trainer.running is False
    finally:
        await trainer.stop()
        monkeypatch.delenv("RECALIBRATION_TRAINING_ENABLED", raising=False)
        reset_settings_cache()


@pytest.mark.asyncio
async def test_trainer_loop_survives_a_failing_round(monkeypatch) -> None:
    """One bad round must not silently end training for the process lifetime."""
    monkeypatch.setenv("RECALIBRATION_TRAINING_ENABLED", "true")
    reset_settings_cache()

    second_attempt = asyncio.Event()
    attempts = 0

    async def exploding_train() -> None:
        nonlocal attempts
        attempts += 1
        if attempts >= 2:
            second_attempt.set()
        raise RuntimeError("training blew up")

    monkeypatch.setattr(trainer_module, "train_once", exploding_train)
    monkeypatch.setattr(RecalibrationTrainer, "_interval_seconds", staticmethod(lambda: 0.0))
    # Win the leader lock unconditionally: with no Redis in tests the real
    # lock fails closed, and this loop would spin without ever training.
    monkeypatch.setattr(trainer_module, "elected", _always_leader)

    trainer = RecalibrationTrainer()
    try:
        assert trainer.start() is True
        await asyncio.wait_for(second_attempt.wait(), timeout=5)
        # Still alive after two consecutive failures.
        assert trainer.running is True
    finally:
        await trainer.stop()
        monkeypatch.delenv("RECALIBRATION_TRAINING_ENABLED", raising=False)
        reset_settings_cache()

    assert trainer.running is False


@pytest.mark.asyncio
async def test_configured_interval_has_a_floor(monkeypatch) -> None:
    """A misconfigured zero must not spin the loop."""
    monkeypatch.setenv("RECALIBRATION_TRAIN_INTERVAL_MINUTES", "0")
    reset_settings_cache()
    try:
        assert RecalibrationTrainer._interval_seconds() >= 60.0
    finally:
        monkeypatch.delenv("RECALIBRATION_TRAIN_INTERVAL_MINUTES", raising=False)
        reset_settings_cache()


# ----------------------------------------------------------- admin endpoints


async def _register(client, email: str) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "SuperSecret-123", "full_name": "Test User"},
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _promote(db, email: str) -> None:
    user = (await db.execute(select(User).where(User.email == email))).scalar_one()
    user.role = UserRole.ADMIN
    await db.flush()


@pytest.mark.asyncio
async def test_train_endpoint_is_admin_only(client) -> None:
    """Training rewrites process-wide ranking state, not the caller's own data."""
    headers = await _register(client, "recal.researcher@example.com")
    response = await client.post("/api/v1/attribution/recalibration/train", headers=headers)
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_status_endpoint_is_admin_only(client) -> None:
    headers = await _register(client, "recal.viewer@example.com")
    response = await client.get("/api/v1/attribution/recalibration/status", headers=headers)
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_train_endpoint_runs_a_round(client, db_session, monkeypatch) -> None:
    monkeypatch.setenv("RECALIBRATION_MIN_SAMPLES", "4")
    reset_settings_cache()
    try:
        headers = await _register(client, "recal.admin@example.com")
        await _promote(db_session, "recal.admin@example.com")
        await _seed_measured_run(db_session, MIXED_OUTCOMES)

        response = await client.post("/api/v1/attribution/recalibration/train", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()

        assert body["trained"] is True
        assert body["samples"] == 4
        assert body["positives"] == 2
        assert body["version"] == 1
    finally:
        monkeypatch.delenv("RECALIBRATION_MIN_SAMPLES", raising=False)
        reset_settings_cache()


@pytest.mark.asyncio
async def test_train_endpoint_reports_why_it_declined(client, db_session) -> None:
    """Declining is a normal outcome and must be legible, not a failure."""
    headers = await _register(client, "recal.thin@example.com")
    await _promote(db_session, "recal.thin@example.com")
    await _seed_measured_run(db_session, [(0.9, 0.9, True), (0.1, 0.1, False)])

    response = await client.post("/api/v1/attribution/recalibration/train", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["trained"] is False
    assert body["reason"] == "insufficient_samples"
    assert body["version"] is None


@pytest.mark.asyncio
async def test_status_reports_measurements_and_active_weights(
    client, db_session, monkeypatch
) -> None:
    monkeypatch.setenv("RECALIBRATION_MIN_SAMPLES", "4")
    reset_settings_cache()
    try:
        headers = await _register(client, "recal.status@example.com")
        await _promote(db_session, "recal.status@example.com")
        await _seed_measured_run(db_session, MIXED_OUTCOMES)

        before = await client.get("/api/v1/attribution/recalibration/status", headers=headers)
        assert before.status_code == 200, before.text
        assert before.json()["measured_samples"] == 4
        assert before.json()["active_weights"] is None

        await client.post("/api/v1/attribution/recalibration/train", headers=headers)

        after = (
            await client.get("/api/v1/attribution/recalibration/status", headers=headers)
        ).json()
        assert after["active_weights"]["version"] == 1
        assert after["document_priors"] == 4
        # Measuring and training are on; applying to live ranking is not.
        assert after["training_enabled"] is True
        assert after["applying_enabled"] is False
    finally:
        monkeypatch.delenv("RECALIBRATION_MIN_SAMPLES", raising=False)
        reset_settings_cache()


@pytest.mark.asyncio
async def test_train_endpoint_reports_a_rejected_promotion(client, db_session, monkeypatch) -> None:
    """An operator must be able to see that ranking deliberately did not move."""
    monkeypatch.setenv("RECALIBRATION_MIN_SAMPLES", "4")
    reset_settings_cache()
    try:
        headers = await _register(client, "recal.hysteresis@example.com")
        await _promote(db_session, "recal.hysteresis@example.com")
        await _seed_measured_run(db_session, MIXED_OUTCOMES)

        first = await client.post("/api/v1/attribution/recalibration/train", headers=headers)
        assert first.json()["promoted"] is True
        assert first.json()["incumbent_loss"] is None

        # Same data again: an equal challenger must not take over.
        second = await client.post("/api/v1/attribution/recalibration/train", headers=headers)
        body = second.json()

        assert body["trained"] is True
        assert body["promoted"] is False
        assert body["reason"] == "not_better_than_incumbent"
        assert body["incumbent_loss"] is not None

        status = (
            await client.get("/api/v1/attribution/recalibration/status", headers=headers)
        ).json()
        assert status["active_weights"]["version"] == 1, "still the first weights"
    finally:
        monkeypatch.delenv("RECALIBRATION_MIN_SAMPLES", raising=False)
        reset_settings_cache()


@pytest.mark.asyncio
async def test_only_the_leader_replica_trains(monkeypatch) -> None:
    """Phase 6 left this as a runbook step; Phase 7 makes it structural.

    Every replica runs the loop, so without a cluster-wide lock N replicas
    train N times on the same data.
    """
    monkeypatch.setenv("RECALIBRATION_TRAINING_ENABLED", "true")
    reset_settings_cache()

    trained = 0
    ticked = asyncio.Event()

    async def counting_train() -> None:
        nonlocal trained
        trained += 1
        ticked.set()

    monkeypatch.setattr(trainer_module, "train_once", counting_train)
    monkeypatch.setattr(RecalibrationTrainer, "_interval_seconds", staticmethod(lambda: 0.0))
    monkeypatch.setattr(trainer_module, "elected", _never_leader)

    follower = RecalibrationTrainer()
    try:
        assert follower.start() is True
        # Give the loop room to tick several times without ever training.
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(ticked.wait(), timeout=0.3)
        assert trained == 0, "a follower replica must never train"
    finally:
        await follower.stop()
        monkeypatch.delenv("RECALIBRATION_TRAINING_ENABLED", raising=False)
        reset_settings_cache()
