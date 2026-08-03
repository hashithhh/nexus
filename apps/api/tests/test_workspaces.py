"""Integration tests for workspaces, membership, and RBAC."""

from __future__ import annotations

import pytest


async def _register(client, email: str) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "SuperSecret-123", "full_name": "Test User"},
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.mark.asyncio
async def test_workspaces_require_auth(client):
    response = await client.get("/api/v1/workspaces")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_create_list_and_get_workspace(client):
    headers = await _register(client, "ws.owner@example.com")

    created = await client.post(
        "/api/v1/workspaces",
        json={"name": "Research Team", "description": "Phase 5 tests"},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["my_role"] == "owner"
    assert body["member_count"] == 1
    ws_id = body["id"]

    listing = await client.get("/api/v1/workspaces", headers=headers)
    assert listing.status_code == 200
    assert [w["id"] for w in listing.json()] == [ws_id]

    detail = await client.get(f"/api/v1/workspaces/{ws_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["name"] == "Research Team"


@pytest.mark.asyncio
async def test_invite_is_case_insensitive_on_email(client):
    owner = await _register(client, "case.owner@example.com")
    # Invitee registered with capitals; the invite uses a different case.
    await _register(client, "Mixed.Case@Example.com")
    ws_id = (await client.post("/api/v1/workspaces", json={"name": "Case"}, headers=owner)).json()[
        "id"
    ]

    invited = await client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"email": "mixed.case@example.com", "role": "member"},
        headers=owner,
    )
    assert invited.status_code == 201, invited.text


@pytest.mark.asyncio
async def test_non_member_gets_404_not_403(client):
    owner = await _register(client, "ws.owner2@example.com")
    outsider = await _register(client, "ws.outsider@example.com")
    ws_id = (
        await client.post("/api/v1/workspaces", json={"name": "Private"}, headers=owner)
    ).json()["id"]

    response = await client.get(f"/api/v1/workspaces/{ws_id}", headers=outsider)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_invite_roles_and_rbac_matrix(client):
    owner = await _register(client, "rbac.owner@example.com")
    member = await _register(client, "rbac.member@example.com")
    viewer = await _register(client, "rbac.viewer@example.com")

    ws_id = (await client.post("/api/v1/workspaces", json={"name": "RBAC"}, headers=owner)).json()[
        "id"
    ]

    # Owner invites a member and a viewer by email.
    invited = await client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"email": "rbac.member@example.com", "role": "member"},
        headers=owner,
    )
    assert invited.status_code == 201, invited.text
    assert invited.json()["role"] == "member"

    invited2 = await client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"email": "rbac.viewer@example.com", "role": "viewer"},
        headers=owner,
    )
    assert invited2.status_code == 201

    # Duplicate invite conflicts.
    dup = await client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"email": "rbac.member@example.com", "role": "member"},
        headers=owner,
    )
    assert dup.status_code == 409

    # Unknown email 404s.
    unknown = await client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"email": "nobody@example.com", "role": "member"},
        headers=owner,
    )
    assert unknown.status_code == 404

    # Members can read but not manage.
    members_list = await client.get(f"/api/v1/workspaces/{ws_id}/members", headers=member)
    assert members_list.status_code == 200
    assert len(members_list.json()) == 3

    forbidden_invite = await client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"email": "rbac.viewer@example.com", "role": "member"},
        headers=member,
    )
    assert forbidden_invite.status_code == 403

    forbidden_update = await client.patch(
        f"/api/v1/workspaces/{ws_id}",
        json={"name": "Hijacked"},
        headers=viewer,
    )
    assert forbidden_update.status_code == 403

    # Viewer can still read the workspace.
    ok_read = await client.get(f"/api/v1/workspaces/{ws_id}", headers=viewer)
    assert ok_read.status_code == 200
    assert ok_read.json()["my_role"] == "viewer"


@pytest.mark.asyncio
async def test_member_management_rules(client):
    owner = await _register(client, "rules.owner@example.com")
    member = await _register(client, "rules.member@example.com")

    ws_id = (await client.post("/api/v1/workspaces", json={"name": "Rules"}, headers=owner)).json()[
        "id"
    ]
    await client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"email": "rules.member@example.com", "role": "member"},
        headers=owner,
    )
    members = (await client.get(f"/api/v1/workspaces/{ws_id}/members", headers=owner)).json()
    owner_id = next(m["user_id"] for m in members if m["role"] == "owner")
    member_id = next(m["user_id"] for m in members if m["role"] == "member")

    # Promote member to admin.
    promoted = await client.patch(
        f"/api/v1/workspaces/{ws_id}/members/{member_id}",
        json={"role": "admin"},
        headers=owner,
    )
    assert promoted.status_code == 200
    assert promoted.json()["role"] == "admin"

    # Owner role is immutable and the owner can't be removed.
    change_owner = await client.patch(
        f"/api/v1/workspaces/{ws_id}/members/{owner_id}",
        json={"role": "member"},
        headers=owner,
    )
    assert change_owner.status_code == 422

    remove_owner = await client.delete(
        f"/api/v1/workspaces/{ws_id}/members/{owner_id}", headers=owner
    )
    assert remove_owner.status_code == 422

    # Self-leave works for non-owners.
    leave = await client.delete(f"/api/v1/workspaces/{ws_id}/members/{member_id}", headers=member)
    assert leave.status_code == 200

    # Gone after leaving: workspace 404s for the departed member.
    after = await client.get(f"/api/v1/workspaces/{ws_id}", headers=member)
    assert after.status_code == 404


@pytest.mark.asyncio
async def test_soft_delete_workspace(client):
    owner = await _register(client, "del.owner@example.com")
    ws_id = (
        await client.post("/api/v1/workspaces", json={"name": "Doomed"}, headers=owner)
    ).json()["id"]

    deleted = await client.delete(f"/api/v1/workspaces/{ws_id}", headers=owner)
    assert deleted.status_code == 200

    listing = await client.get("/api/v1/workspaces", headers=owner)
    assert listing.json() == []

    detail = await client.get(f"/api/v1/workspaces/{ws_id}", headers=owner)
    assert detail.status_code == 404
