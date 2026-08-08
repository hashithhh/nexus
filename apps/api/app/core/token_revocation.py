"""Refresh-token revocation — a Redis denylist keyed by JWT id (``jti``).

Access tokens are short-lived (30 minutes by default, see
``ACCESS_TOKEN_EXPIRE_MINUTES``) and are never checked here: their exposure
window is already bounded, and adding a Redis round trip to every
authenticated request would put Redis on the hot path of the whole API for a
marginal gain. Refresh tokens live for days, so logout — and, later, "sign out
this device" — need a way to kill one before it expires on its own.

**Fail open, like the rate limiter and shared cache.** The refresh flow has no
other Redis dependency today; making it require Redis would turn a Redis blip
into "nobody can refresh a session," which is worse than the narrow window a
revoked-but-not-yet-expired token opens during that blip. A circuit breaker
skips Redis entirely after one failure, so an outage costs one slow call, not
one per refresh.

**TTL matches the token's remaining life, never longer.** A denylist entry
that outlives the token it blocks wastes Redis memory forever; matching the
token's own ``exp`` means the key expires itself the moment the token would
have anyway.
"""

from __future__ import annotations

from app.core.breaker import CircuitBreaker
from app.core.logging import get_logger
from app.db.redis import get_redis

logger = get_logger(__name__)

_KEY_PREFIX = "revoked_refresh"

breaker = CircuitBreaker("token_revocation")


async def revoke_refresh_token(jti: str, ttl_seconds: int) -> None:
    """Deny ``jti`` for the remainder of its natural life.

    A non-positive TTL means the token is already expired — nothing to do.
    """
    if ttl_seconds <= 0 or breaker.is_open:
        return
    try:
        redis = get_redis()
        await redis.set(f"{_KEY_PREFIX}:{jti}", "1", ex=ttl_seconds)
    except Exception as exc:
        breaker.record_failure()
        logger.warning("token_revocation_write_failed", error=str(exc), jti=jti)


async def is_refresh_token_revoked(jti: str) -> bool:
    """True if ``jti`` was explicitly revoked (e.g. via logout).

    Returns False — i.e. "allow" — on any Redis failure. See the module
    docstring for why that is the right default here.
    """
    if breaker.is_open:
        return False
    try:
        redis = get_redis()
        return bool(await redis.exists(f"{_KEY_PREFIX}:{jti}"))
    except Exception as exc:
        breaker.record_failure()
        logger.warning("token_revocation_check_failed", error=str(exc), jti=jti)
        return False


def reset_breaker() -> None:
    """Test helper: close the circuit immediately (mirrors ratelimit/cache)."""
    breaker.reset()
