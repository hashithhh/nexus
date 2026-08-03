"""Auth flow tests: register, login, me, refresh, duplicate prevention."""

from __future__ import annotations

import pytest

VALID_EMAIL = "alice@example.com"
VALID_PASSWORD = "SuperSecret-123"


@pytest.mark.asyncio
async def test_register_creates_user_and_returns_token(client):
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": VALID_EMAIL, "password": VALID_PASSWORD, "full_name": "Alice"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["access_token"]
    assert body["token_type"] == "bearer"
    assert body["user"]["email"] == VALID_EMAIL
    assert body["user"]["full_name"] == "Alice"
    assert body["user"]["role"] == "researcher"


@pytest.mark.asyncio
async def test_register_rejects_short_password(client):
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": "short@example.com", "password": "123"},
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_register_rejects_duplicate_email(client):
    payload = {"email": "dup@example.com", "password": VALID_PASSWORD}
    r1 = await client.post("/api/v1/auth/register", json=payload)
    assert r1.status_code == 201
    r2 = await client.post("/api/v1/auth/register", json=payload)
    assert r2.status_code == 409


@pytest.mark.asyncio
async def test_login_with_valid_credentials(client):
    await client.post(
        "/api/v1/auth/register",
        json={"email": "bob@example.com", "password": VALID_PASSWORD},
    )
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "bob@example.com", "password": VALID_PASSWORD},
    )
    assert response.status_code == 200
    assert response.json()["access_token"]


@pytest.mark.asyncio
async def test_login_with_wrong_password_fails(client):
    await client.post(
        "/api/v1/auth/register",
        json={"email": "carol@example.com", "password": VALID_PASSWORD},
    )
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "carol@example.com", "password": "wrong-password-xxx"},
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_me_requires_auth(client):
    response = await client.get("/api/v1/auth/me")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_me_returns_profile(client):
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": "dave@example.com", "password": VALID_PASSWORD},
    )
    token = reg.json()["access_token"]
    response = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.json()["email"] == "dave@example.com"


@pytest.mark.asyncio
async def test_openapi_declares_bearer_auth_for_protected_routes(client):
    response = await client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()

    assert "HTTPBearer" in spec["components"]["securitySchemes"]
    assert spec["paths"]["/api/v1/auth/me"]["get"]["security"] == [{"HTTPBearer": []}]
    assert spec["paths"]["/api/v1/documents/upload"]["post"]["security"] == [{"HTTPBearer": []}]
    assert spec["paths"]["/api/v1/documents/search"]["post"]["security"] == [{"HTTPBearer": []}]
    assert not any(
        param.get("name") == "authorization"
        for param in spec["paths"]["/api/v1/documents/upload"]["post"].get("parameters", [])
    )


@pytest.mark.asyncio
async def test_refresh_flow(client):
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": "erin@example.com", "password": VALID_PASSWORD},
    )
    refresh_token = reg.json()["refresh_token"]

    # A valid refresh token yields a new token pair.
    ok = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    assert ok.status_code == 200, ok.text
    assert ok.json()["access_token"]

    # An invalid refresh token is rejected.
    bad = await client.post("/api/v1/auth/refresh", json={"refresh_token": "not-a-real-token"})
    assert bad.status_code == 401
