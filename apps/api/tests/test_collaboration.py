"""Integration tests for Phase 5 sharing: sessions, memories, export."""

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


async def _workspace_with_member(client, owner, member_email: str, role: str) -> str:
    ws_id = (await client.post("/api/v1/workspaces", json={"name": "Team"}, headers=owner)).json()[
        "id"
    ]
    invited = await client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"email": member_email, "role": role},
        headers=owner,
    )
    assert invited.status_code == 201, invited.text
    return ws_id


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
async def test_share_session_and_member_reads_it(client):
    owner = await _register(client, "share.owner@example.com")
    teammate = await _register(client, "share.member@example.com")
    ws_id = await _workspace_with_member(client, owner, "share.member@example.com", "member")
    session_id = await _session_with_messages(client, owner, "Shared research")

    # Teammate cannot see it before sharing.
    hidden = await client.get(f"/api/v1/sessions/{session_id}", headers=teammate)
    assert hidden.status_code == 404

    shared = await client.patch(
        f"/api/v1/sessions/{session_id}",
        json={"workspace_id": ws_id},
        headers=owner,
    )
    assert shared.status_code == 200, shared.text
    assert shared.json()["workspace_id"] == ws_id

    # Teammate can now read the full transcript.
    visible = await client.get(f"/api/v1/sessions/{session_id}", headers=teammate)
    assert visible.status_code == 200
    assert len(visible.json()["messages"]) == 2

    # But cannot rename it (writes stay owner-only).
    rename = await client.patch(
        f"/api/v1/sessions/{session_id}",
        json={"title": "Hijacked"},
        headers=teammate,
    )
    assert rename.status_code == 404

    # It appears in the workspace's shared sessions list.
    listing = await client.get(f"/api/v1/workspaces/{ws_id}/sessions", headers=teammate)
    assert listing.status_code == 200
    assert [s["id"] for s in listing.json()["items"]] == [session_id]

    # Unshare hides it again.
    unshared = await client.patch(
        f"/api/v1/sessions/{session_id}",
        json={"workspace_id": None},
        headers=owner,
    )
    assert unshared.status_code == 200
    assert unshared.json()["workspace_id"] is None
    gone = await client.get(f"/api/v1/sessions/{session_id}", headers=teammate)
    assert gone.status_code == 404


@pytest.mark.asyncio
async def test_viewer_cannot_share_into_workspace(client):
    owner = await _register(client, "vshare.owner@example.com")
    viewer = await _register(client, "vshare.viewer@example.com")
    ws_id = await _workspace_with_member(client, owner, "vshare.viewer@example.com", "viewer")
    session_id = await _session_with_messages(client, viewer, "Viewer's chat")

    denied = await client.patch(
        f"/api/v1/sessions/{session_id}",
        json={"workspace_id": ws_id},
        headers=viewer,
    )
    assert denied.status_code == 403


@pytest.mark.asyncio
async def test_share_requires_membership(client):
    owner = await _register(client, "mshare.owner@example.com")
    outsider = await _register(client, "mshare.outsider@example.com")
    ws_id = (
        await client.post("/api/v1/workspaces", json={"name": "Closed"}, headers=owner)
    ).json()["id"]
    session_id = await _session_with_messages(client, outsider, "Outsider chat")

    denied = await client.patch(
        f"/api/v1/sessions/{session_id}",
        json={"workspace_id": ws_id},
        headers=outsider,
    )
    assert denied.status_code == 404  # workspace hidden from non-members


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


@pytest.mark.asyncio
async def test_memory_sharing_and_team_listing(client):
    owner = await _register(client, "tm.owner@example.com")
    teammate = await _register(client, "tm.member@example.com")
    ws_id = await _workspace_with_member(client, owner, "tm.member@example.com", "member")

    memory = await client.post(
        "/api/v1/memories",
        json={"content": "The team prefers PostgreSQL over MySQL", "memory_type": "semantic"},
        headers=owner,
    )
    assert memory.status_code == 201, memory.text
    memory_id = memory.json()["id"]

    # Not visible in team listing before sharing.
    empty = await client.get(f"/api/v1/workspaces/{ws_id}/memories", headers=teammate)
    assert empty.status_code == 200
    assert empty.json()["total"] == 0

    shared = await client.patch(
        f"/api/v1/memories/{memory_id}",
        json={"workspace_id": ws_id},
        headers=owner,
    )
    assert shared.status_code == 200, shared.text
    assert shared.json()["workspace_id"] == ws_id

    team = await client.get(f"/api/v1/workspaces/{ws_id}/memories", headers=teammate)
    assert team.status_code == 200
    assert team.json()["total"] == 1
    assert team.json()["items"][0]["content"].startswith("The team prefers")

    # Outsiders see nothing.
    outsider = await _register(client, "tm.outsider@example.com")
    denied = await client.get(f"/api/v1/workspaces/{ws_id}/memories", headers=outsider)
    assert denied.status_code == 404
