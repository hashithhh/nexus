"""Liveness/readiness + Prometheus metrics endpoint.

Readiness checks each external dependency we depend on for serving real traffic:
the database and Redis. If either is unreachable the endpoint returns 503 so a
load balancer can stop routing requests.
"""

from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AuthenticationError
from app.core.logging import get_logger
from app.core.observability import metrics_response
from app.db.redis import get_redis
from app.db.session import get_db
from app.schemas.common import Message, Readiness

router = APIRouter(tags=["health"])
logger = get_logger(__name__)


@router.get("/health", response_model=Message, status_code=status.HTTP_200_OK)
async def health() -> Message:
    """Liveness probe — process is up."""
    return Message(message="ok")


@router.get(
    "/ready",
    status_code=status.HTTP_200_OK,
    response_model=Readiness,
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": Readiness}},
)
async def ready(db: AsyncSession = Depends(get_db)) -> JSONResponse:
    """Readiness probe — DB and Redis are reachable."""
    checks: dict[str, str] = {}

    try:
        await db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as e:
        logger.warning("ready_db_failed", error=str(e))
        checks["database"] = "fail"

    try:
        await get_redis().ping()
        checks["redis"] = "ok"
    except Exception as e:
        logger.warning("ready_redis_failed", error=str(e))
        checks["redis"] = "fail"

    healthy = all(v == "ok" for v in checks.values())
    code = status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(
        status_code=code,
        content=Readiness.model_validate(
            {"status": "ready" if healthy else "degraded", "checks": checks}
        ).model_dump(),
    )


def _require_metrics_access(request: Request) -> None:
    """Gate `/metrics` behind a bearer token when one is configured.

    Left open when ``METRICS_TOKEN`` is unset — the usual case for a
    container-internal Prometheus scrape on a network no external client can
    reach. Deployments that expose the API port publicly must set the token.
    """
    settings = get_settings()
    if not settings.metrics_token:
        return
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(token.strip(), settings.metrics_token):
        raise AuthenticationError("Missing or invalid metrics token")


@router.get("/metrics", include_in_schema=False, dependencies=[Depends(_require_metrics_access)])
async def metrics() -> Response:
    return metrics_response()
