"""Auth flow tests: register, login, me, refresh, duplicate prevention."""

from __future__ import annotations

import pytest

from app.core import token_revocation

VALID_EMAIL = "alice@example.com"
VALID_PASSWORD = "SuperSecret-123"


class FakeRedis:
    """Just enough Redis for rotation and revocation (see test_token_revocation.py)."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    async def set(
        self, key: str, value: str, ex: int | None = None, nx: bool = False
    ) -> bool | None:
        if nx and key in self.data:
            return None
        self.data[key] = value
        return True

    async def get(self, key: str) -> str | None:
        return self.data.get(key)

    async def exists(self, key: str) -> int:
        return 1 if key in self.data else 0


@pytest.fixture
def fake_revocation_redis(monkeypatch):
    """Give the revocation denylist a real (fake) Redis so logout has somewhere to write.

    Without this, the module's Redis calls fail immediately in the offline
    test environment and fall open — which is correct production behaviour,
    but would make a test of the revocation path itself vacuous.
    """
    token_revocation.breaker.reset()
    store = FakeRedis()
    monkeypatch.setattr(token_revocation, "get_redis", lambda: store)
    yield store
    token_revocation.breaker.reset()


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


@pytest.mark.asyncio
async def test_logout_with_no_body_still_succeeds(client):
    """Older clients that predate revocation call /auth/logout with no body."""
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": "frank@example.com", "password": VALID_PASSWORD},
    )
    access_token = reg.json()["access_token"]

    response = await client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_logout_revokes_the_refresh_token(client, fake_revocation_redis):
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": "grace@example.com", "password": VALID_PASSWORD},
    )
    access_token = reg.json()["access_token"]
    refresh_token = reg.json()["refresh_token"]

    logout = await client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": refresh_token},
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert logout.status_code == 200

    # The revoked refresh token can no longer mint new tokens.
    reused = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    assert reused.status_code == 401


async def _register(client, email: str) -> dict:
    reg = await client.post(
        "/api/v1/auth/register", json={"email": email, "password": VALID_PASSWORD}
    )
    assert reg.status_code == 201, reg.text
    return reg.json()


async def _refresh(client, token: str):
    return await client.post("/api/v1/auth/refresh", json={"refresh_token": token})


@pytest.mark.asyncio
async def test_a_refresh_token_works_once(client, fake_revocation_redis):
    first = (await _register(client, "heidi@example.com"))["refresh_token"]

    rotated = await _refresh(client, first)
    assert rotated.status_code == 200, rotated.text
    second = rotated.json()["refresh_token"]
    assert second != first

    # A second tab racing the first: refused, but the session survives.
    again = await _refresh(client, first)
    assert again.status_code == 401
    assert (await _refresh(client, second)).status_code == 200


@pytest.mark.asyncio
async def test_replaying_a_used_refresh_token_ends_the_session(
    client, fake_revocation_redis, monkeypatch, db_session
):
    from sqlalchemy import select

    from app.models.audit import AuditLog

    first = (await _register(client, "ivan@example.com"))["refresh_token"]
    second = (await _refresh(client, first)).json()["refresh_token"]

    # Past the grace window, a repeat is a replay, not a race.
    monkeypatch.setattr(token_revocation, "REUSE_GRACE_SECONDS", -1)
    replay = await _refresh(client, first)
    assert replay.status_code == 401

    # Both the attacker's copy and the legitimate rotated token are dead.
    assert (await _refresh(client, second)).status_code == 401
    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert "auth.token.reuse_detected" in actions


@pytest.mark.asyncio
async def test_logout_ends_every_token_rotated_from_the_same_login(client, fake_revocation_redis):
    reg = await _register(client, "judy@example.com")
    first = reg["refresh_token"]
    second = (await _refresh(client, first)).json()["refresh_token"]
    third = (await _refresh(client, second)).json()["refresh_token"]

    logout = await client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": second},
        headers={"Authorization": f"Bearer {reg['access_token']}"},
    )
    assert logout.status_code == 200
    # Logging out with an older token still ends the newest one.
    assert (await _refresh(client, third)).status_code == 401


@pytest.mark.asyncio
async def test_another_login_is_a_separate_session(client, fake_revocation_redis):
    reg = await _register(client, "ken@example.com")
    login = await client.post(
        "/api/v1/auth/login", json={"email": "ken@example.com", "password": VALID_PASSWORD}
    )
    other_device = login.json()["refresh_token"]

    await client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": reg["refresh_token"]},
        headers={"Authorization": f"Bearer {reg['access_token']}"},
    )
    assert (await _refresh(client, other_device)).status_code == 200


@pytest.mark.asyncio
async def test_a_refresh_token_without_a_family_still_rotates(client, fake_revocation_redis):
    """Tokens issued before families existed keep working until they expire."""
    from datetime import UTC, datetime, timedelta

    import jwt

    from app.core.config import get_settings

    reg = await _register(client, "lena@example.com")
    settings = get_settings()
    claims = jwt.decode(
        reg["refresh_token"], settings.jwt_secret, algorithms=[settings.jwt_algorithm]
    )
    claims.pop("fam")
    claims["exp"] = datetime.now(UTC) + timedelta(days=1)
    legacy = jwt.encode(claims, settings.jwt_secret, algorithm=settings.jwt_algorithm)

    rotated = await _refresh(client, legacy)
    assert rotated.status_code == 200
    assert (await _refresh(client, legacy)).status_code == 401
