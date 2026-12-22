"""Conversation export endpoints."""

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


async def _session_with_messages(client, headers, title: str) -> str:
    session_id = str(uuid.uuid4())
    created = await client.post(
        "/api/v1/sessions", json={"id": session_id, "title": title}, headers=headers
    )
    assert created.status_code == 201
    stored = await client.post(
        f"/api/v1/sessions/{session_id}/messages",
        json={
            "messages": [
                {
                    "id": str(uuid.uuid4()),
                    "role": "user",
                    "content": "What is retrieval-augmented generation?",
                    "createdAt": 1_760_000_000_000,
                },
                {
                    "id": str(uuid.uuid4()),
                    "role": "assistant",
                    "content": "RAG grounds answers in retrieved sources.",
                    "agentName": "ResearchAgent",
                    "createdAt": 1_760_000_001_000,
                },
            ]
        },
        headers=headers,
    )
    assert stored.status_code == 200, stored.text
    return session_id


@pytest.mark.asyncio
async def test_export_markdown_and_json(client):
    owner = await _register(client, "export.owner@example.com")
    session_id = await _session_with_messages(client, owner, "Export me")

    md = await client.get(f"/api/v1/sessions/{session_id}/export", headers=owner)
    assert md.status_code == 200
    assert md.headers["content-type"].startswith("text/markdown")
    assert "attachment" in md.headers["content-disposition"]
    assert "# Export me" in md.text
    assert "ResearchAgent" in md.text

    js = await client.get(f"/api/v1/sessions/{session_id}/export?format=json", headers=owner)
    assert js.status_code == 200
    body = js.json()
    assert body["title"] == "Export me"
    assert len(body["messages"]) == 2

    # Export requires read access.
    stranger = await _register(client, "export.stranger@example.com")
    denied = await client.get(f"/api/v1/sessions/{session_id}/export", headers=stranger)
    assert denied.status_code == 404
