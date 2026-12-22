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
from app.models.attribution import AttributionRetrieval
from app.models.user import User
from app.rag.retrieval.context import ContextRetriever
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
    # Retrieval scores are captured alongside each passage snapshot.
    assert top.hybrid_score >= 0.0
    assert top.keyword_score > 0.0


@pytest.mark.asyncio
async def test_capture_reconstruction_matches_live_retrieval(db_session) -> None:
    """The captured chunk set equals what the live retrieval path returns."""
    user = await _make_user(db_session, "attr.faithful@example.com")
    await _ingest(db_session, user.id, "a.txt", "Alpha document about photosynthesis in plants.")
    await _ingest(db_session, user.id, "b.txt", "Beta document about quantum entanglement physics.")

    query = "Tell me about photosynthesis from my documents"
    live = await ContextRetriever(db_session).retrieve(query=query, user_id=user.id)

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


async def test_live_snapshot_survives_deleted_document(db_session):
    user = await _make_user(db_session, "live.snapshot@example.com")
    await _ingest(
        db_session, user.id, "solar.txt", "The Zephyr solar panel is 24 percent efficient."
    )
    query = "What is the Zephyr solar panel efficiency in my document?"
    live = await ContextRetriever(db_session).retrieve(query=query, user_id=user.id)
    assert live.chunks
    await RetrievalService(db_session).delete_document(
        uuid.UUID(str(live.chunks[0].metadata["document_id"])), owner_id=user.id
    )
    run = await AttributionCaptureService(db_session).capture(
        message_id=uuid.uuid4(), query=query, answer="24 percent.", user_id=user.id, retrieval=live
    )
    stored = (await db_session.scalars(select(AttributionRetrieval))).one()
    assert stored.chunk_id == live.chunks[0].source_id
    assert run.run_metadata["reconstructed"] is False


async def test_scheduler_bounds_sessions_and_drains(monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    from app.attribution import scheduler

    active = peak = 0
    ready = asyncio.Event()
    release = asyncio.Event()

    @asynccontextmanager
    async def session():
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        ready.set()
        try:
            await release.wait()
            yield AsyncMock()
        finally:
            active -= 1

    monkeypatch.setattr(scheduler, "get_session_factory", lambda: session)
    capture = AsyncMock(side_effect=RuntimeError("measurement failed"))
    monkeypatch.setattr(scheduler.AttributionCaptureService, "capture", capture)
    monkeypatch.setattr(scheduler, "_slots", None)
    monkeypatch.setattr(scheduler.get_settings(), "attribution_concurrency", 1)
    monkeypatch.setattr(scheduler.get_settings(), "attribution_max_pending", 3)
    tasks = [
        schedule_capture(message_id=uuid.uuid4(), query="q", answer="a", user_id=None)
        for _ in range(4)
    ]
    assert all(tasks[:3]) and tasks[3] is None
    await asyncio.wait_for(ready.wait(), timeout=1)
    release.set()
    await scheduler.drain_captures()
    assert capture.await_count == 3
    assert peak == 1 and active == 0
    assert not scheduler._pending
