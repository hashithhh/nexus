"""Pytest configuration: test settings + isolated async DB + app client.

Tests run against an in-memory SQLite instance so the suite is fully offline
and fast. The ORM uses a dialect-agnostic GUID type (see app/db/types.py), so
the same models run against Postgres in production and SQLite here.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

# Force deterministic test settings before the app is imported.
os.environ.setdefault("ENV", "test")
os.environ.setdefault("JWT_SECRET", "test-secret-not-for-production-use-32chars")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
# No Redis runs in CI, and the Redis-backed features all degrade gracefully
# rather than failing — which means they degrade by *timing out* first. Left
# on, that silently adds a connection timeout per breaker cooldown to the whole
# suite. Tests that actually exercise them opt in and inject a fake client.
os.environ.setdefault("CACHE_ENABLED", "false")
os.environ.setdefault("RATE_LIMIT_ENABLED", "false")
os.environ.setdefault("OPENAI_API_KEY", "test-openai-key")
# Pin the offline provider explicitly. EMBEDDING_PROVIDER defaults to "auto",
# which resolves to OpenAI whenever a key is present — and the line above sets
# a fake one, so without this the suite would make real network calls.
os.environ.setdefault("EMBEDDING_PROVIDER", "local")
# Same for the claim check: "auto" would depend on which models are installed.
os.environ.setdefault("CLAIM_CHECK", "lexical")

import app.models  # noqa: F401  (registers all models on Base.metadata)
from app.attribution import scheduler
from app.db.base import Base
from app.db.session import get_db
from app.main import app as fastapi_app


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture
async def engine():
    _engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        future=True,
        connect_args={"check_same_thread": False},
    )
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield _engine
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await _engine.dispose()


@pytest_asyncio.fixture
async def db_session(engine) -> AsyncIterator[AsyncSession]:
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session


@pytest_asyncio.fixture
async def client(db_session: AsyncSession, engine, monkeypatch) -> AsyncIterator[AsyncClient]:
    """HTTP client wired to use the per-test in-memory DB session."""

    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        try:
            yield db_session
        except Exception:
            await db_session.rollback()
            raise

    # Background capture opens its own session outside FastAPI dependencies.
    # Bind it to the test engine too, even when a developer has a real .env.
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    monkeypatch.setattr(scheduler, "get_session_factory", lambda: factory)
    fastapi_app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=fastapi_app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac
    finally:
        await scheduler.drain_captures()
        fastapi_app.dependency_overrides.clear()
