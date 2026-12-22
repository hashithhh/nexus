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
    assert "http_requests_in_progress" in response.text
    assert "nexus_jobs_total" in response.text
    await client.get("/never-label-this-path")
    scraped = (await client.get("/metrics")).text
    assert "__unmatched__" in scraped
    assert "never-label-this-path" not in scraped


@pytest.mark.asyncio
async def test_traced_browser_preflight_with_included_routers(monkeypatch):
    from unittest.mock import patch

    from httpx import ASGITransport, AsyncClient

    from app.core.config import get_settings
    from app.main import create_app

    settings = get_settings()
    monkeypatch.setattr(settings, "enable_otel", True)
    with (
        patch("opentelemetry.trace.set_tracer_provider"),
        patch("opentelemetry.sdk.trace.export.BatchSpanProcessor"),
    ):
        traced = create_app()
    async with AsyncClient(transport=ASGITransport(app=traced), base_url="http://test") as browser:
        origin = settings.cors_origins_list[0]
        response = await browser.options(
            "/api/v1/auth/register",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin
        assert (await browser.get("/api/v1/jobs")).status_code == 401
