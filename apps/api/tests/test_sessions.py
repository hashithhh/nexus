"""Integration tests for the sessions persistence API and documents list."""

from __future__ import annotations

import uuid

import pytest


async def _register(client, email: str) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "SuperSecret-123", "full_name": "Test User"},
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.mark.asyncio
async def test_sessions_require_auth(client):
    response = await client.get("/api/v1/sessions")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_sessions_crud_and_message_roundtrip(client):
    headers = await _register(client, "sessions.tester@example.com")
    session_id = str(uuid.uuid4())

    # Create with a client-generated id (offline-first sync contract).
    created = await client.post(
        "/api/v1/sessions",
        json={"id": session_id, "title": "Memory research", "pinned": False},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    assert created.json()["id"] == session_id

    # Idempotent re-create returns the same session.
    again = await client.post(
        "/api/v1/sessions",
        json={"id": session_id, "title": "Memory research", "pinned": False},
        headers=headers,
    )
    assert again.status_code == 201
    assert again.json()["id"] == session_id

    listing = await client.get("/api/v1/sessions", headers=headers)
    assert listing.status_code == 200
    assert [s["id"] for s in listing.json()["items"]] == [session_id]

    # Bulk message replace, in the web client's camelCase shape.
    messages = [
        {
            "id": str(uuid.uuid4()),
            "role": "user",
            "content": "What is a shared memory substrate?",
            "createdAt": 1_760_000_000_000,
        },
        {
            "id": str(uuid.uuid4()),
            "role": "assistant",
            "content": "It compounds context across sessions [1].",
            "agentName": "ResearchAgent",
            "modelUsed": "gpt-4o-mini",
            "sources": [{"index": 1, "kind": "document", "filename": "survey.pdf"}],
            "toolCalls": [{"tool": "hybrid_retrieval", "durationMs": 12}],
            "reasoning": "Routing signals — research 2.",
            "createdAt": 1_760_000_005_000,
        },
    ]
    stored = await client.post(
        f"/api/v1/sessions/{session_id}/messages",
        json={"messages": messages},
        headers=headers,
    )
    assert stored.status_code == 200, stored.text

    detail = await client.get(f"/api/v1/sessions/{session_id}", headers=headers)
    assert detail.status_code == 200
    returned = detail.json()["messages"]
    assert len(returned) == 2
    assert returned[0]["content"] == messages[0]["content"]
    assert returned[1]["agentName"] == "ResearchAgent"
    assert returned[1]["sources"][0]["filename"] == "survey.pdf"
    assert returned[1]["toolCalls"][0]["tool"] == "hybrid_retrieval"
    assert returned[1]["createdAt"] == messages[1]["createdAt"]

    assert returned[1]["serverMessageId"] is None

    paged = await client.get(
        f"/api/v1/sessions/{session_id}/messages?limit=1&offset=1", headers=headers
    )
    assert paged.status_code == 200
    assert paged.json()["total"] == 2
    assert len(paged.json()["items"]) == 1
    assert paged.json()["items"][0]["role"] == "assistant"

    renamed = await client.patch(
        f"/api/v1/sessions/{session_id}",
        json={"title": "Renamed", "pinned": True},
        headers=headers,
    )
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "Renamed"
    assert renamed.json()["pinned"] is True

    deleted = await client.delete(f"/api/v1/sessions/{session_id}", headers=headers)
    assert deleted.status_code == 200

    # Soft-deleted sessions vanish from reads…
    assert (await client.get(f"/api/v1/sessions/{session_id}", headers=headers)).status_code == 404
    assert (await client.get("/api/v1/sessions", headers=headers)).json()["items"] == []

    # …but a sync re-create revives them.
    revived = await client.post(
        "/api/v1/sessions",
        json={"id": session_id, "title": "Revived", "pinned": False},
        headers=headers,
    )
    assert revived.status_code == 201
    assert (await client.get(f"/api/v1/sessions/{session_id}", headers=headers)).status_code == 200


@pytest.mark.asyncio
async def test_sessions_are_owner_scoped(client):
    owner = await _register(client, "owner.sessions@example.com")
    intruder = await _register(client, "intruder.sessions@example.com")

    session_id = str(uuid.uuid4())
    created = await client.post(
        "/api/v1/sessions",
        json={"id": session_id, "title": "Private"},
        headers=owner,
    )
    assert created.status_code == 201

    assert (await client.get(f"/api/v1/sessions/{session_id}", headers=intruder)).status_code == 404
    assert (
        await client.delete(f"/api/v1/sessions/{session_id}", headers=intruder)
    ).status_code == 404
    # The messages upsert must never attach to a foreign session either.
    intruder_push = await client.post(
        f"/api/v1/sessions/{session_id}/messages",
        json={
            "messages": [
                {
                    "id": str(uuid.uuid4()),
                    "role": "user",
                    "content": "hijack attempt",
                    "createdAt": 1_760_000_000_000,
                }
            ]
        },
        headers=intruder,
    )
    assert intruder_push.status_code == 404
    assert (await client.get("/api/v1/sessions", headers=intruder)).json()["items"] == []


@pytest.mark.asyncio
async def test_deleted_session_is_not_resurrected_by_message_push(client):
    """A stale/in-flight message push after a delete must not revive the
    conversation — the delete is authoritative."""
    headers = await _register(client, "resurrect.sessions@example.com")
    session_id = str(uuid.uuid4())

    created = await client.post(
        "/api/v1/sessions",
        json={"id": session_id, "title": "To be deleted"},
        headers=headers,
    )
    assert created.status_code == 201

    deleted = await client.delete(f"/api/v1/sessions/{session_id}", headers=headers)
    assert deleted.status_code == 200

    # A late message push (e.g. a queued mirror write) must 404, not revive.
    late_push = await client.post(
        f"/api/v1/sessions/{session_id}/messages",
        json={
            "messages": [
                {
                    "id": str(uuid.uuid4()),
                    "role": "user",
                    "content": "are you still there?",
                    "createdAt": 1_760_000_000_000,
                }
            ]
        },
        headers=headers,
    )
    assert late_push.status_code == 404
    # Still gone from reads and the list.
    assert (await client.get(f"/api/v1/sessions/{session_id}", headers=headers)).status_code == 404
    assert (await client.get("/api/v1/sessions", headers=headers)).json()["items"] == []


@pytest.mark.asyncio
async def test_messages_push_before_create_upserts_session(client):
    """Offline-first ordering: a messages push for an unknown id creates
    the session instead of 404ing (the create call may still be in flight)."""
    headers = await _register(client, "race.sessions@example.com")
    session_id = str(uuid.uuid4())

    pushed = await client.post(
        f"/api/v1/sessions/{session_id}/messages",
        json={
            "messages": [
                {
                    "id": str(uuid.uuid4()),
                    "role": "user",
                    "content": "What is a shared memory substrate in agents?",
                    "createdAt": 1_760_000_000_000,
                }
            ]
        },
        headers=headers,
    )
    assert pushed.status_code == 200, pushed.text

    # Session now exists, titled from the first user turn.
    detail = await client.get(f"/api/v1/sessions/{session_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["title"].startswith("What is a shared memory substrate")
    assert len(detail.json()["messages"]) == 1

    # The late-arriving create is idempotent and must not wipe messages.
    late_create = await client.post(
        "/api/v1/sessions",
        json={"id": session_id, "title": "What is a shared memory substrate…"},
        headers=headers,
    )
    assert late_create.status_code == 201
    detail_after = await client.get(f"/api/v1/sessions/{session_id}", headers=headers)
    assert len(detail_after.json()["messages"]) == 1


@pytest.mark.asyncio
async def test_server_message_id_survives_the_round_trip(client):
    """Phase 6: attribution is keyed by the server's turn id, not the client's.

    If this field is dropped on the way through, reloaded history can never
    fetch its attribution — the id exists only in the SSE envelope.
    """
    headers = await _register(client, "servermsg.sessions@example.com")
    session_id = str(uuid.uuid4())
    server_message_id = str(uuid.uuid4())

    pushed = await client.post(
        f"/api/v1/sessions/{session_id}/messages",
        json={
            "messages": [
                {
                    "id": str(uuid.uuid4()),
                    "role": "assistant",
                    "content": "The Zephyr panel reaches 24 percent efficiency.",
                    "serverMessageId": server_message_id,
                    "createdAt": 1_760_000_000_000,
                }
            ]
        },
        headers=headers,
    )
    assert pushed.status_code == 200, pushed.text

    detail = await client.get(f"/api/v1/sessions/{session_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["messages"][0]["serverMessageId"] == server_message_id


@pytest.mark.asyncio
async def test_documents_list_endpoint(client):
    headers = await _register(client, "docs.tester@example.com")

    empty = await client.get("/api/v1/documents", headers=headers)
    assert empty.status_code == 200
    assert empty.json()["items"] == []

    upload = await client.post(
        "/api/v1/documents/upload",
        files={
            "file": ("notes.md", b"# Memory\nShared substrates compound context.", "text/markdown")
        },
        headers=headers,
    )
    assert upload.status_code == 201, upload.text

    listing = await client.get("/api/v1/documents", headers=headers)
    assert listing.status_code == 200
    items = listing.json()["items"]
    assert len(items) == 1
    assert items[0]["filename"] == "notes.md"
    assert items[0]["chunk_count"] >= 1
    assert items[0]["doc_metadata"]["size"] == len(b"# Memory\nShared substrates compound context.")


async def test_unicode_export_and_moderation_roundtrip(client):
    headers = await _register(client, "export.labels@example.com")
    sid = str(uuid.uuid4())
    path = f"/api/v1/sessions/{sid}"
    messages = [
        {"role": "user", "content": "తెలుగు ప్రశ్న", "createdAt": 1000, "id": str(uuid.uuid4())},
        {
            "role": "assistant",
            "content": "Answer",
            "createdAt": 2000,
            "id": str(uuid.uuid4()),
            "flagged": True,
            "flaggedCategories": ["review"],
            "sources": [{"filename": "paper.pdf"}],
        },
    ]
    stored = await client.post(path + "/messages", headers=headers, json={"messages": messages})
    assert stored.status_code == 200
    result = (await client.get(path, headers=headers)).json()["messages"][1]
    assert result["flagged"] and result["flaggedCategories"] == ["review"]
    for fmt in ("markdown", "json"):
        response = await client.get(path + "/export?format=" + fmt, headers=headers)
        assert response.status_code == 200
        assert "filename*=UTF-8''" in response.headers["content-disposition"]
        assert "paper.pdf" in response.text


async def test_local_schema_upgrade_preserves_existing_messages(engine, monkeypatch):
    from types import SimpleNamespace

    from app.db import session

    monkeypatch.setattr(session, "get_engine", lambda: engine)
    monkeypatch.setattr(
        session, "get_settings", lambda: SimpleNamespace(uses_sqlite=True, is_prod=False)
    )
    async with engine.begin() as conn:
        await conn.exec_driver_sql("DROP TABLE chat_messages")
        await conn.exec_driver_sql("CREATE TABLE chat_messages (content TEXT)")
        await conn.exec_driver_sql("INSERT INTO chat_messages VALUES ('old message')")
    await session.create_database_schema()
    await session.create_database_schema()
    async with engine.connect() as conn:
        result = await conn.exec_driver_sql(
            "SELECT content, flagged, flagged_categories FROM chat_messages"
        )
        assert result.one() == ("old message", 0, None)
