"""Admin data-retention/export endpoints — Phase 9.

Covers both compliance operations end to end: `GET .../export` must return
everything a user's data spans (chat, documents), and
`DELETE /admin/users/{id}` must actually remove it (hard delete, not the
soft `deleted_at` pattern used elsewhere) while leaving an audit trail per
`app/core/audit.py`. Both are admin-only.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.models.audit import AuditLog
from app.models.chat import ChatMessage, ChatSession
from app.models.rag import Document
from app.models.user import User, UserRole
from app.rag.retrieval.service import RetrievalService


async def _register(client, email: str) -> str:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "SuperSecret-123", "full_name": "Test User"},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["access_token"])


async def _make_admin(client, db, email: str) -> dict[str, str]:
    token = await _register(client, email)
    user = (await db.execute(select(User).where(User.email == email))).scalar_one()
    user.role = UserRole.ADMIN
    await db.flush()
    return {"Authorization": f"Bearer {token}"}


async def _seed_user_data(db, email: str) -> User:
    """Create a target user (direct DB insert) with one of each owned item."""
    user = User(email=email, hashed_password="x", full_name="Target User")
    db.add(user)
    await db.flush()

    session = ChatSession(owner_id=user.id, title="Test chat")
    db.add(session)
    await db.flush()
    db.add(
        ChatMessage(
            session_id=session.id,
            role="user",
            content="Hello there",
            client_created_at=datetime.now(UTC),
        )
    )
    await db.flush()

    await RetrievalService(db).ingest_document(
        filename="notes.txt",
        content=b"Some ingested document text for the target user.",
        content_type="text/plain",
        owner_id=user.id,
    )
    return user


# ------------------------------------------------------------------- access


@pytest.mark.asyncio
async def test_export_requires_admin(client, db_session):
    target = await _seed_user_data(db_session, "export.target1@example.com")
    headers = {"Authorization": f"Bearer {await _register(client, 'plain.user1@example.com')}"}

    response = await client.get(f"/api/v1/admin/users/{target.id}/export", headers=headers)
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_hard_delete_requires_admin(client, db_session):
    target = await _seed_user_data(db_session, "export.target2@example.com")
    headers = {"Authorization": f"Bearer {await _register(client, 'plain.user2@example.com')}"}

    response = await client.delete(f"/api/v1/admin/users/{target.id}", headers=headers)
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_export_404_for_unknown_user(client, db_session):
    headers = await _make_admin(client, db_session, "admin.export404@example.com")
    response = await client.get(f"/api/v1/admin/users/{uuid.uuid4()}/export", headers=headers)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_hard_delete_404_for_unknown_user(client, db_session):
    headers = await _make_admin(client, db_session, "admin.delete404@example.com")
    response = await client.delete(f"/api/v1/admin/users/{uuid.uuid4()}", headers=headers)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_admin_cannot_hard_delete_self(client, db_session):
    headers = await _make_admin(client, db_session, "admin.self@example.com")
    self_id = (
        await db_session.execute(select(User.id).where(User.email == "admin.self@example.com"))
    ).scalar_one()

    response = await client.delete(f"/api/v1/admin/users/{self_id}", headers=headers)
    assert response.status_code == 422


# ------------------------------------------------------------------- export


@pytest.mark.asyncio
async def test_export_returns_full_user_data(client, db_session):
    target = await _seed_user_data(db_session, "export.target3@example.com")
    headers = await _make_admin(client, db_session, "admin.export@example.com")

    response = await client.get(f"/api/v1/admin/users/{target.id}/export", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["user"]["email"] == "export.target3@example.com"
    assert len(body["sessions"]) == 1
    assert body["sessions"][0]["messages"][0]["content"] == "Hello there"
    assert "memories" not in body
    assert len(body["documents"]) == 1
    assert body["documents"][0]["filename"] == "notes.txt"
    assert body["documents"][0]["chunks"], "expected at least one exported chunk"

    entries = (
        (await db_session.execute(select(AuditLog).where(AuditLog.action == "user.data.exported")))
        .scalars()
        .all()
    )
    assert len(entries) == 1
    assert entries[0].resource_id == target.id
    assert entries[0].detail["exported_email"] == "export.target3@example.com"


# -------------------------------------------------------------- hard delete


@pytest.mark.asyncio
async def test_hard_delete_removes_all_owned_data(client, db_session):
    target = await _seed_user_data(db_session, "delete.target1@example.com")
    target_id = target.id
    headers = await _make_admin(client, db_session, "admin.delete@example.com")

    response = await client.delete(f"/api/v1/admin/users/{target_id}", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"]["chat_messages"] == 1
    assert body["deleted"]["chat_sessions"] == 1
    assert body["deleted"]["documents"] == 1
    assert body["deleted"]["document_chunks"] >= 1

    assert (await db_session.get(User, target_id)) is None
    assert (
        await db_session.execute(select(ChatSession).where(ChatSession.owner_id == target_id))
    ).scalar_one_or_none() is None
    assert (
        await db_session.execute(select(Document).where(Document.owner_id == target_id))
    ).scalar_one_or_none() is None

    entries = (
        (await db_session.execute(select(AuditLog).where(AuditLog.action == "user.hard_deleted")))
        .scalars()
        .all()
    )
    assert len(entries) == 1
    assert entries[0].resource_id == target_id
    assert entries[0].detail["deleted_email"] == "delete.target1@example.com"


# ------------------------------------------------------------ lodestone


@pytest.fixture
def lodestone_backend(monkeypatch):
    """VECTOR_BACKEND=lodestone, served by the in-memory fake from the backend tests."""
    from test_lodestone_backend import FakeLodestone

    from app.api.routers import admin
    from app.rag.vector_backend import LodestoneClient

    fake = FakeLodestone()
    client = LodestoneClient("http://lodestone.test", transport=fake)
    monkeypatch.setattr(admin, "lodestone_enabled", lambda: True)
    monkeypatch.setattr(admin, "default_client", lambda: client)
    return fake, client


async def _ingest_with_vectors(db, client, owner_id: uuid.UUID, text: bytes) -> None:
    await RetrievalService(db, lodestone=client).ingest_document(
        filename="vectors.txt", content=text, content_type="text/plain", owner_id=owner_id
    )


async def _vector_ids(db, owner_id: uuid.UUID) -> set[int]:
    from app.models.rag import Chunk, Embedding

    rows = await db.execute(
        select(Embedding.vector_key)
        .join(Chunk, Chunk.id == Embedding.chunk_id)
        .join(Document, Document.id == Chunk.document_id)
        .where(Document.owner_id == owner_id)
    )
    return {key for key in rows.scalars() if key is not None}


async def test_hard_delete_removes_the_users_lodestone_vectors(
    client, db_session, lodestone_backend
):
    fake, lodestone = lodestone_backend
    target = await _seed_user_data(db_session, "delete.vectors@example.com")
    await _ingest_with_vectors(db_session, lodestone, target.id, b"Target user vectors.")
    target_keys = set(fake.vectors)
    bystander = User(email="bystander@example.com", hashed_password="x")
    db_session.add(bystander)
    await db_session.flush()
    await _ingest_with_vectors(db_session, lodestone, bystander.id, b"Someone else's vectors.")
    bystander_keys = set(fake.vectors) - target_keys
    assert target_keys and bystander_keys
    headers = await _make_admin(client, db_session, "admin.vectors@example.com")
    owned = await _vector_ids(db_session, target.id)

    response = await client.delete(f"/api/v1/admin/users/{target.id}", headers=headers)

    assert response.status_code == 200, response.text
    assert response.json()["deleted"]["lodestone_vectors"] == len(owned)
    assert set(fake.vectors) == bystander_keys


async def test_vectors_that_cannot_be_deleted_are_recorded(
    client, db_session, lodestone_backend, monkeypatch
):
    import asyncio

    fake, lodestone = lodestone_backend
    target = await _seed_user_data(db_session, "delete.stuck@example.com")
    await _ingest_with_vectors(db_session, lodestone, target.id, b"Vectors that will stick.")
    stuck = await _vector_ids(db_session, target.id)
    headers = await _make_admin(client, db_session, "admin.stuck@example.com")

    async def no_wait(_seconds: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    fake.fail_writes = True
    response = await client.delete(f"/api/v1/admin/users/{target.id}", headers=headers)

    # The Postgres delete stands; the leftover vectors are on the record.
    assert response.status_code == 200, response.text
    assert response.json()["deleted"]["lodestone_vectors"] == 0
    assert (await db_session.get(User, target.id)) is None
    entry = (
        await db_session.execute(
            select(AuditLog).where(AuditLog.action == "user.hard_delete.vectors_left")
        )
    ).scalar_one()
    assert {int(k) for k in entry.detail["lodestone_vector_ids"]} == stuck


async def test_export_includes_attribution_records(client, db_session):
    from app.models.attribution import (
        AttributionClaim,
        AttributionEdge,
        AttributionRetrieval,
        AttributionRun,
    )

    target = await _seed_user_data(db_session, "export.attribution@example.com")
    run = AttributionRun(
        message_id=uuid.uuid4(),
        user_id=target.id,
        query="What efficiency did the trial measure?",
        answer="It measured 24 percent.",
        status="completed",
    )
    db_session.add(run)
    await db_session.flush()
    passage = AttributionRetrieval(
        run_id=run.id, rank=0, content="Efficiency was 24 percent.", document_title="notes.txt"
    )
    claim = AttributionClaim(
        run_id=run.id,
        claim_index=0,
        text="It measured 24 percent.",
        char_start=0,
        char_end=23,
        support_score=0.9,
        supported=True,
    )
    db_session.add_all([passage, claim])
    await db_session.flush()
    db_session.add(
        AttributionEdge(
            claim_id=claim.id, retrieval_id=passage.id, rank=0, causal_score=0.8, necessity=0.7
        )
    )
    await db_session.flush()
    headers = await _make_admin(client, db_session, "admin.attribution@example.com")

    response = await client.get(f"/api/v1/admin/users/{target.id}/export", headers=headers)

    assert response.status_code == 200, response.text
    [exported] = response.json()["attribution"]
    assert exported["query"] == "What efficiency did the trial measure?"
    assert exported["retrievals"][0]["content"] == "Efficiency was 24 percent."
    [exported_claim] = exported["claims"]
    assert exported_claim["supported"] is True
    assert exported_claim["evidence"][0]["retrieval_id"] == exported["retrievals"][0]["id"]
