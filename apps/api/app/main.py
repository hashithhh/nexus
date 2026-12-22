"""Application factory and entrypoint.

Run with:
    uvicorn app.main:app --reload --port 8000
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routers import (
    admin,
    agents,
    attribution,
    auth,
    documents,
    health,
    jobs,
    sessions,
)
from app.attribution.entailment import get_entailment_model
from app.attribution.scheduler import drain_captures
from app.core.body_limit import BodyLimitMiddleware
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.core.observability import (
    MetricsMiddleware,
    RequestIdMiddleware,
    configure_otel,
)
from app.core.security_headers import SecurityHeadersMiddleware
from app.db.redis import close_redis, get_redis
from app.db.session import create_database_schema, dispose_engine
from app.rag.embeddings.service import EmbeddingError, build_embedding_provider
from app.services.jobs import start_workers, stop_workers


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Startup/shutdown lifecycle."""
    settings = get_settings()
    configure_logging()
    logger = get_logger("app.lifespan")
    logger.info("startup", env=settings.env, app=app.title)

    try:
        await create_database_schema()
        logger.info("database_schema_ready")
    except Exception as e:
        logger.exception("database_schema_initialization_failed", error=str(e))
        raise

    # Fail the whole process at boot, not the first RAG request, when
    # EMBEDDING_PROVIDER=auto would silently degrade to non-semantic hash
    # embeddings in staging/production (see build_embedding_provider()).
    # Explicit EMBEDDING_PROVIDER=local is unaffected and does not raise.
    try:
        build_embedding_provider()
        if settings.rag_reranker_enabled:
            from app.rag.retrieval.reranker import get_reranker

            get_reranker()
        if settings.attribution_enabled and settings.job_workers:
            get_entailment_model()
        logger.info("embedding_provider_ready")
    except (EmbeddingError, ValueError) as e:
        logger.exception("model_setup_failed", error=str(e))
        raise

    # Warm the Redis connection so connection errors surface early.
    try:
        await get_redis().ping()
        logger.info("redis_connected")
    except Exception as e:
        logger.warning("redis_unavailable_at_startup", error=str(e))

    start_workers()

    try:
        yield
    finally:
        logger.info("shutdown_begin")
        await drain_captures()
        await stop_workers()
        await close_redis()
        await dispose_engine()
        logger.info("shutdown_complete")


def create_app() -> FastAPI:
    """Build and configure the FastAPI application."""
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description="Document research API with per-claim evidence",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    # --- Middleware (the last one added runs first) ---
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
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
    api_router.include_router(agents.router)
    api_router.include_router(documents.router)
    api_router.include_router(sessions.router)
    api_router.include_router(attribution.router)
    api_router.include_router(admin.router)
    api_router.include_router(jobs.router)
    app.include_router(health.router)
    app.include_router(api_router)

    # --- Error handlers + observability ---
    register_exception_handlers(app)
    configure_otel(app)

    return app


app = create_app()
