"""Phase 6 Stage 1 — off-path attribution capture.

Verifies that capture records a pending run plus a faithful snapshot of the
retrieved chunks (with their retrieval features), that reconstruction matches
what the live retrieval path would return, and that the scheduler is a no-op
when attribution is disabled.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.attribution.capture import AttributionCaptureService
from app.attribution.scheduler import schedule_capture
from app.core.config import reset_settings_cache
from app.memory.pipeline import MemoryPipeline
from app.models.attribution import AttributionRetrieval
from app.models.user import User
from app.rag.retrieval.service import RetrievalService


async def _make_user(db, email: str) -> User:
    user = User(email=email, hashed_password="x", full_name=email.split("@")[0])
    db.add(user)
    await db.flush()
    return user


async def _ingest(db, owner_id, filename: str, text: str) -> None:
    await RetrievalService(db).ingest_document(
        filename=filename,
        content=text.encode("utf-8"),
        content_type="text/plain",
        owner_id=owner_id,
    )


@pytest.mark.asyncio
async def test_capture_stores_pending_run_with_retrieved_chunks(db_session) -> None:
    user = await _make_user(db_session, "attr.user@example.com")
    await _ingest(
        db_session,
        user.id,
        "solar.txt",
        "The Zephyr solar panel has an efficiency of 24 percent and a 25 year warranty.",
    )

    message_id = uuid.uuid4()
    run = await AttributionCaptureService(db_session).capture(
        message_id=message_id,
        query="What is the efficiency of the Zephyr solar panel?",
        answer="The Zephyr solar panel is 24% efficient. Source: solar.txt",
        user_id=user.id,
        agent_name="ResearchAgent",
        model_used="gpt-4o-mini",
    )

    assert run.status == "pending"
    assert run.message_id == message_id
    assert run.answer.startswith("The Zephyr")
    assert run.run_metadata["agent_name"] == "ResearchAgent"

    retrievals = (
        (
            await db_session.execute(
                select(AttributionRetrieval)
                .where(AttributionRetrieval.run_id == run.id)
                .order_by(AttributionRetrieval.rank)
            )
        )
        .scalars()
        .all()
    )
    assert retrievals, "expected a retrieved-chunk snapshot"
    top = retrievals[0]
    assert "Zephyr" in top.content
    assert top.document_title == "solar.txt"
    assert top.chunk_id is not None
    assert top.document_id is not None
    # Retrieval features are captured for the Stage 4 recalibrator.
    assert top.hybrid_score >= 0.0
    assert top.keyword_score > 0.0


@pytest.mark.asyncio
async def test_capture_reconstruction_matches_live_retrieval(db_session) -> None:
    """The captured chunk set equals what the live retrieval path returns."""
    user = await _make_user(db_session, "attr.faithful@example.com")
    await _ingest(db_session, user.id, "a.txt", "Alpha document about photosynthesis in plants.")
    await _ingest(db_session, user.id, "b.txt", "Beta document about quantum entanglement physics.")

    query = "Tell me about photosynthesis from my documents"
    live = await MemoryPipeline(db_session).retrieve_and_fuse(query=query, user_id=user.id)

    run = await AttributionCaptureService(db_session).capture(
        message_id=uuid.uuid4(), query=query, answer="...", user_id=user.id
    )
    captured = (
        (
            await db_session.execute(
                select(AttributionRetrieval)
                .where(AttributionRetrieval.run_id == run.id)
                .order_by(AttributionRetrieval.rank)
            )
        )
        .scalars()
        .all()
    )

    assert [c.chunk_id for c in captured] == [ch.source_id for ch in live.chunks]
    assert run.route == live.route


@pytest.mark.asyncio
async def test_scheduler_no_op_when_disabled(monkeypatch) -> None:
    monkeypatch.setenv("ATTRIBUTION_ENABLED", "false")
    reset_settings_cache()
    try:
        task = schedule_capture(message_id=uuid.uuid4(), query="q", answer="a", user_id=None)
        assert task is None
    finally:
        monkeypatch.delenv("ATTRIBUTION_ENABLED", raising=False)
        reset_settings_cache()
