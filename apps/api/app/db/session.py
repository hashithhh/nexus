"""Async SQLAlchemy engine + session factory.

The engine is created lazily from settings; `get_db` is the FastAPI dependency
that yields an async session per request. `engine` and `SessionLocal` are
module-level so they can be patched in tests.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def _build_engine() -> AsyncEngine:
    settings = get_settings()
    engine_kwargs: dict[str, Any] = {
        "echo": settings.database_echo,
        "pool_pre_ping": True,
        "future": True,
    }
    if not settings.uses_sqlite:
        engine_kwargs["pool_size"] = settings.database_pool_size
        engine_kwargs["max_overflow"] = settings.database_max_overflow

    return create_async_engine(
        settings.effective_database_url,
        **engine_kwargs,
    )


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = _build_engine()
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
    return _session_factory


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency: yields a scoped async session."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


def reset_engine() -> None:
    """Test helper: reset the cached engine/session factory."""
    global _engine, _session_factory
    _engine = None
    _session_factory = None


async def dispose_engine() -> None:
    global _engine, _session_factory
    _session_factory = None
    if _engine is not None:
        await _engine.dispose()
        _engine = None


async def create_database_schema() -> None:
    """Create tables for local SQLite development.

    PostgreSQL environments should use Alembic migrations instead.
    """
    settings = get_settings()
    if not settings.uses_sqlite or settings.is_prod:
        return

    import app.models  # noqa: F401
    from app.db.base import Base

    async with get_engine().begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # Local SQLite databases are bootstrapped without the PostgreSQL
        # migration chain. create_all leaves existing tables untouched.
        info = await conn.exec_driver_sql("PRAGMA table_info(chat_messages)")
        columns = {row["name"] for row in info.mappings()}
        if "flagged" not in columns:
            await conn.exec_driver_sql(
                "ALTER TABLE chat_messages ADD COLUMN flagged BOOLEAN NOT NULL DEFAULT 0"
            )
        if "flagged_categories" not in columns:
            await conn.exec_driver_sql(
                "ALTER TABLE chat_messages ADD COLUMN flagged_categories JSON"
            )
