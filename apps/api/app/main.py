"""Application factory and entrypoint.

Run with:
    uvicorn app.main:app --reload --port 8000
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routers import auth, health
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.core.observability import (
    MetricsMiddleware,
    RequestIdMiddleware,
    configure_otel,
)
from app.db.redis import close_redis, get_redis
from app.db.session import dispose_engine


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Startup/shutdown lifecycle."""
    settings = get_settings()
    configure_logging()
    logger = get_logger("app.lifespan")
    logger.info("startup", env=settings.env, app=app.title)

    # Warm the Redis connection so connection errors surface early.
    try:
        await get_redis().ping()
        logger.info("redis_connected")
    except Exception as e:
        logger.warning("redis_unavailable_at_startup", error=str(e))

    try:
        yield
    finally:
        logger.info("shutdown_begin")
        await close_redis()
        await dispose_engine()
        logger.info("shutdown_complete")


def create_app() -> FastAPI:
    """Build and configure the FastAPI application."""
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description="Multi-Agent AI Research Platform API",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    # --- Middleware (outermost first) ---
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(MetricsMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["x-request-id"],
    )

    # --- Routers ---
    api_router = APIRouter(prefix=settings.api_v1_prefix)
    api_router.include_router(auth.router)
    app.include_router(health.router)
    app.include_router(api_router)

    # --- Error handlers + observability ---
    register_exception_handlers(app)
    configure_otel(app)

    return app


app = create_app()
