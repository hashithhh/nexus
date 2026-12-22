"""Refresh-token rotation and revocation, kept in Redis by JWT id (``jti``).

**Every refresh token is single-use.** ``POST /auth/refresh`` consumes the
token it is given with one atomic ``SET … NX`` and returns a new pair, so a
copied refresh token stops working as soon as its owner next refreshes.

**Reuse revokes the whole session.** Each refresh token carries a family id
(``fam``) that starts at login and passes to every token rotated from it.
Presenting a token that was already consumed means two parties hold the same
session, and the server cannot tell which one is legitimate. So it revokes
the family, and both must sign in again. This is the rotation-with-reuse-
detection scheme in the OAuth 2.0 Security Best Current Practice (RFC 9700
§4.14.2).

**A short grace window keeps a benign race from logging people out.** Browser
tabs share one stored refresh token, so two tabs can refresh at the same
moment. The loser of that race is refused (one token, one new pair) but the
family survives if the repeat arrives within ``REUSE_GRACE_SECONDS`` of the
first use. A replay of a stolen token after that window revokes the family.

**Access tokens are never checked here.** They are short-lived (30 minutes by
default, ``ACCESS_TOKEN_EXPIRE_MINUTES``), and a Redis round trip on every
authenticated request would put Redis on the hot path of the whole API for a
marginal gain.

**Fail open, like the rate limiter and shared cache.** Making refresh require
Redis would turn a Redis blip into "nobody can refresh a session", which is
worse than the narrow window a reused or revoked token opens during that
blip. A circuit breaker skips Redis entirely after one failure, so an outage
costs one slow call, not one per refresh.

**Every key's TTL matches the life of the token or session it covers, never
longer**, so entries expire on their own when the token would have anyway.
"""

from __future__ import annotations

import time
from enum import StrEnum

from app.core.breaker import CircuitBreaker
from app.core.logging import get_logger
from app.db.redis import get_redis

logger = get_logger(__name__)

_KEY_PREFIX = "revoked_refresh"
_FAMILY_PREFIX = "revoked_family"
_REVOKED = "revoked"

REUSE_GRACE_SECONDS = 30

breaker = CircuitBreaker("token_revocation")


class Consumption(StrEnum):
    """Outcome of presenting a refresh token for rotation."""

    FIRST_USE = "first_use"  # rotate it
    CONCURRENT = "concurrent"  # refuse, keep the session: a near-simultaneous repeat
    REUSED = "reused"  # refuse and revoke the family: a replay
    REVOKED = "revoked"  # refuse: logged out


async def revoke_refresh_token(jti: str, ttl_seconds: int) -> None:
    """Deny ``jti`` for the remainder of its natural life.

    A non-positive TTL means the token is already expired — nothing to do.
    """
    await _set(f"{_KEY_PREFIX}:{jti}", _REVOKED, ttl_seconds)


async def revoke_family(family: str, ttl_seconds: int) -> None:
    """Deny every refresh token descended from the login that started ``family``."""
    await _set(f"{_FAMILY_PREFIX}:{family}", _REVOKED, ttl_seconds)


async def is_refresh_token_revoked(jti: str) -> bool:
    """True if ``jti`` was revoked or already consumed.

    Returns False — i.e. "allow" — on any Redis failure. See the module
    docstring for why that is the right default here.
    """
    return await _exists(f"{_KEY_PREFIX}:{jti}")


async def is_family_revoked(family: str) -> bool:
    """True if the session ``family`` belongs to was revoked. False if Redis is down."""
    return await _exists(f"{_FAMILY_PREFIX}:{family}")


async def consume_refresh_token(jti: str, ttl_seconds: int) -> Consumption:
    """Atomically mark ``jti`` used and report whether this was its first use.

    Fails open to FIRST_USE when Redis is unavailable.
    """
    if ttl_seconds <= 0 or breaker.is_open:
        return Consumption.FIRST_USE
    key = f"{_KEY_PREFIX}:{jti}"
    now = time.time()
    try:
        redis = get_redis()
        if await redis.set(key, f"{now:.3f}", ex=ttl_seconds, nx=True):
            return Consumption.FIRST_USE
        previous = await redis.get(key)
    except Exception as exc:
        breaker.record_failure()
        logger.warning("token_consume_failed", error=str(exc), jti=jti)
        return Consumption.FIRST_USE

    value = previous.decode() if isinstance(previous, bytes) else previous
    if value is None:
        # Expired between the two calls: the token itself is expired too.
        return Consumption.REVOKED
    if value == _REVOKED:
        return Consumption.REVOKED
    try:
        used_at = float(value)
    except ValueError:
        return Consumption.REVOKED
    return Consumption.CONCURRENT if now - used_at <= REUSE_GRACE_SECONDS else Consumption.REUSED


async def _set(key: str, value: str, ttl_seconds: int) -> None:
    if ttl_seconds <= 0 or breaker.is_open:
        return
    try:
        redis = get_redis()
        await redis.set(key, value, ex=ttl_seconds)
    except Exception as exc:
        breaker.record_failure()
        logger.warning("token_revocation_write_failed", error=str(exc), key=key)


async def _exists(key: str) -> bool:
    if breaker.is_open:
        return False
    try:
        redis = get_redis()
        return bool(await redis.exists(key))
    except Exception as exc:
        breaker.record_failure()
        logger.warning("token_revocation_check_failed", error=str(exc), key=key)
        return False


def reset_breaker() -> None:
    """Test helper: close the circuit immediately (mirrors ratelimit/cache)."""
    breaker.reset()
