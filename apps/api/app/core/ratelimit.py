"""Per-identity request rate limiting, backed by Redis.

Three properties drove the design:

**Fail open.** A rate limiter that takes the API down when Redis blinks has
made availability worse, not better. Every Redis error here is logged and
treated as "allowed". The limiter protects against load and abuse, not against
a determined attacker who can also knock over Redis.

**Identity before address.** Authenticated requests are counted per user id, so
one user on a shared NAT cannot exhaust everyone else's budget, and rotating
IPs does not reset a logged-in caller's count. Anonymous requests fall back to
client IP, which is all that is available.

**Fixed window, not sliding.** A sliding log costs a Redis entry per request
and an O(n) trim; a fixed window is one INCR plus one EXPIRE. The tradeoff is
burstiness at the boundary — up to 2x the limit across two adjacent windows —
which is acceptable for protecting spend and unacceptable only if these were
hard quotas. They are not.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from fastapi import Request, params, status

from app.core.breaker import CircuitBreaker
from app.core.config import get_settings
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.core.security import TokenError, decode_token
from app.db.redis import get_redis

logger = get_logger(__name__)

_KEY_PREFIX = "ratelimit"

# Failing open is necessary but not sufficient: if every request still
# *attempts* Redis, a dead Redis adds a connection timeout to every request in
# the app. The breaker skips it entirely after a failure, so an outage costs
# one slow request per cooldown rather than one per request.
breaker = CircuitBreaker("ratelimit")


class RateLimitError(AppError):
    """Raised when an identity exceeds its budget for the current window."""

    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    code = "rate_limited"

    def __init__(self, message: str, *, retry_after: int, limit: int) -> None:
        super().__init__(message, retry_after=retry_after, limit=limit)
        # Surfaced as a real header so clients can back off correctly instead
        # of parsing the body.
        self.headers = {"Retry-After": str(retry_after)}


@dataclass(frozen=True)
class Verdict:
    """Outcome of one limiter check."""

    allowed: bool
    limit: int
    remaining: int
    retry_after: int


async def check_limit(identity: str, *, limit: int, window_seconds: int = 60) -> Verdict:
    """Count one request against ``identity`` and report whether it is allowed.

    Returns an allowing verdict when the limit is non-positive or Redis is
    unreachable — see the module docstring on failing open.
    """
    if limit <= 0:
        return Verdict(allowed=True, limit=limit, remaining=0, retry_after=0)

    now = int(time.time())
    if breaker.is_open:
        # Redis failed recently; skip it rather than pay the timeout again.
        return Verdict(allowed=True, limit=limit, remaining=limit, retry_after=0)

    window_start = now - (now % window_seconds)
    reset_in = window_start + window_seconds - now
    key = f"{_KEY_PREFIX}:{identity}:{window_start}"

    try:
        redis = get_redis()
        pipe = redis.pipeline()
        pipe.incr(key)
        # Expire slightly past the window so clock skew cannot strand a key.
        pipe.expire(key, window_seconds + 1)
        used, _ = await pipe.execute()
    except Exception as exc:
        breaker.record_failure()
        logger.warning(
            "rate_limit_unavailable",
            error=str(exc),
            identity=identity,
            cooldown_seconds=breaker.cooldown_seconds,
        )
        return Verdict(allowed=True, limit=limit, remaining=limit, retry_after=0)

    used = int(used)
    return Verdict(
        allowed=used <= limit,
        limit=limit,
        remaining=max(0, limit - used),
        retry_after=reset_in,
    )


def reset_breaker() -> None:
    """Close the circuit immediately. See :meth:`CircuitBreaker.reset`."""
    breaker.reset()


def _identity(request: Request) -> str:
    """User id when the request carries a valid token, else client IP.

    Reads the subject straight off the bearer token rather than depending on
    ``get_current_user``. Two reasons: FastAPI resolves decorator-level
    ``dependencies=[...]`` before the endpoint's own ``Depends`` parameters, so
    a user resolved there is not available yet; and this needs to work on
    routes with no authentication at all (login, register). Costs no DB query.

    The token is verified, not merely decoded — an unverified ``sub`` would let
    a caller pick their own bucket and sidestep the limit entirely.
    """
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() == "bearer" and token.strip():
        try:
            payload = decode_token(token.strip(), expected_type="access")
        except TokenError:
            pass  # Expired or forged — fall through and limit by address.
        else:
            subject = payload.get("sub")
            if subject:
                return f"user:{subject}"

    client = request.client
    return f"ip:{client.host if client else 'unknown'}"


def rate_limit(limit_name: str = "default", *, window_seconds: int = 60) -> params.Depends:
    """Build a dependency enforcing the named budget.

    ``limit_name`` selects the configured ceiling rather than hardcoding a
    number at the call site, so limits stay tunable per deployment without
    touching route code.
    """

    async def dependency(request: Request) -> None:
        settings = get_settings()
        if not settings.rate_limit_enabled:
            return

        limit = {
            "default": settings.rate_limit_per_minute,
            "agent": settings.rate_limit_agent_per_minute,
            "auth": settings.rate_limit_auth_per_minute,
        }.get(limit_name, settings.rate_limit_per_minute)

        verdict = await check_limit(
            f"{limit_name}:{_identity(request)}",
            limit=limit,
            window_seconds=window_seconds,
        )
        if verdict.allowed:
            return

        logger.info(
            "rate_limited",
            bucket=limit_name,
            path=str(request.url.path),
            limit=verdict.limit,
        )
        raise RateLimitError(
            "Too many requests. Please slow down.",
            retry_after=verdict.retry_after,
            limit=verdict.limit,
        )

    return params.Depends(dependency)
