"""Health and readiness tests (Redis is stubbed)."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest


@pytest.mark.asyncio
async def test_health_ok(client):
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"message": "ok"}


@pytest.mark.asyncio
async def test_ready_ok(client):
    with patch("app.api.routers.health.get_redis") as mocked:
        redis_mock = AsyncMock()
        redis_mock.ping = AsyncMock(return_value=True)
        mocked.return_value = redis_mock
        response = await client.get("/ready")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ready"
    assert body["checks"]["database"] == "ok"
    assert body["checks"]["redis"] == "ok"


@pytest.mark.asyncio
async def test_ready_degraded_when_redis_down(client):
    with patch("app.api.routers.health.get_redis") as mocked:
        redis_mock = AsyncMock()
        redis_mock.ping = AsyncMock(side_effect=ConnectionError("no redis"))
        mocked.return_value = redis_mock
        response = await client.get("/ready")
    assert response.status_code == 503
    assert response.json()["status"] == "degraded"


@pytest.mark.asyncio
async def test_metrics_exposed(client):
    response = await client.get("/metrics")
    assert response.status_code == 200
    assert "text/plain" in response.headers.get("content-type", "")
