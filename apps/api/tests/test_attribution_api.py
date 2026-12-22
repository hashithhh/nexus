"""Phase 6 Stage 3 — attribution read API.

Covers the happy path (claims with their causal sources), owner scoping (one
user can never read another's attribution), and the unknown-turn case.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.attribution.capture import AttributionCaptureService
from app.attribution.engine import CausalAttributionEngine
from app.models.attribution import AttributionRun
from app.models.job import Job
from app.models.user import User
from app.rag.retrieval.service import RetrievalService

ANSWER = "The Zephyr panel reaches 24 percent efficiency. Source: solar.txt"


async def _register(client, email: str) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "SuperSecret-123", "full_name": "Test User"},
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _seed_run(db, email: str) -> uuid.UUID:
    """Ingest a document, capture a turn, and analyze it. Returns message_id."""
    user = (await db.execute(select(User).where(User.email == email))).scalar_one()
    await RetrievalService(db).ingest_document(
        filename="solar.txt",
        content=b"The Zephyr solar panel reaches 24 percent efficiency.",
        content_type="text/plain",
        owner_id=user.id,
    )
    message_id = uuid.uuid4()
    run = await AttributionCaptureService(db).capture(
        message_id=message_id,
        query="What efficiency does the Zephyr panel in my documents reach?",
        answer=ANSWER,
        user_id=user.id,
    )
    await CausalAttributionEngine(db).analyze(run)
    await db.flush()
    return message_id


@pytest.mark.asyncio
async def test_get_attribution_returns_claims_with_causal_sources(client, db_session) -> None:
    headers = await _register(client, "api.attr@example.com")
    message_id = await _seed_run(db_session, "api.attr@example.com")

    response = await client.get(f"/api/v1/attribution/{message_id}", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["message_id"] == str(message_id)
    assert body["status"] == "completed"
    assert body["answer"] == ANSWER

    # The citation line is not a claim; the assertion is.
    assert len(body["claims"]) == 1
    claim = body["claims"][0]
    assert claim["text"] == "The Zephyr panel reaches 24 percent efficiency."
    assert claim["supported"] is True
    # Span points back into the answer.
    assert ANSWER[claim["char_start"] : claim["char_end"]] == claim["text"]

    assert claim["sources"], "expected causal sources"
    top = claim["sources"][0]
    assert top["rank"] == 0
    assert top["causal_score"] > 0
    assert "Zephyr" in top["excerpt"]
    assert top["filename"] == "solar.txt"
    assert "necessity" in top
    assert "sufficiency" in top


@pytest.mark.asyncio
async def test_attribution_is_owner_scoped(client, db_session) -> None:
    """Another user's turn reads as absent, not forbidden."""
    await _register(client, "api.owner@example.com")
    outsider = await _register(client, "api.outsider@example.com")
    message_id = await _seed_run(db_session, "api.owner@example.com")

    response = await client.get(f"/api/v1/attribution/{message_id}", headers=outsider)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_unknown_message_returns_404(client) -> None:
    headers = await _register(client, "api.unknown@example.com")
    response = await client.get(f"/api/v1/attribution/{uuid.uuid4()}", headers=headers)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_attribution_requires_authentication(client, db_session) -> None:
    await _register(client, "api.noauth@example.com")
    message_id = await _seed_run(db_session, "api.noauth@example.com")
    response = await client.get(f"/api/v1/attribution/{message_id}")
    assert response.status_code == 401

    assert (await client.get(f"/api/v1/attribution/{message_id}/status")).status_code == 401


@pytest.mark.asyncio
async def test_attribution_status_lifecycle(client, db_session) -> None:
    owner = await _register(client, "status@example.com")
    other = await _register(client, "other@example.com")
    user = await db_session.scalar(select(User).where(User.email == "status@example.com"))
    message_id = uuid.uuid4()
    path = f"/api/v1/attribution/{message_id}"

    async def check(expected, headers=owner):
        response = await client.get(f"{path}/status", headers=headers)
        assert response.status_code == 200
        assert response.json() == {"status": expected}

    await check("none")
    run = AttributionRun(user_id=user.id, message_id=message_id, query="Q", answer=ANSWER)
    db_session.add(run)
    await db_session.flush()
    await check("pending")

    job = Job(owner_id=user.id, kind="attribution", request_key=message_id, run_id=run.id)
    db_session.add(job)
    for state, expected in [("queued", "pending"), ("running", "running"), ("queued", "pending")]:
        job.state = state
        await db_session.flush()
        await check(expected)
        await check("none", other)

    job.state = run.status = "completed"
    await db_session.flush()
    await check("completed")
    await check("none", other)

    # A remeasurement supersedes the status, but the full read keeps its old semantics.
    newer = AttributionRun(
        user_id=user.id,
        message_id=message_id,
        query="Q",
        answer=ANSWER,
        created_at=datetime.now(UTC) + timedelta(seconds=1),
    )
    db_session.add(newer)
    for status in ("failed", "cancelled"):
        newer.status = status
        await db_session.flush()
        await check("failed")
    assert (await client.get(path, headers=owner)).json()["run_id"] == str(run.id)
