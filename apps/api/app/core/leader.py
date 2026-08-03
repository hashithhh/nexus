"""Single-leader election across replicas, via Redis.

Some work must happen once per *cluster*, not once per process. Recalibration
training is the case that forced this: the trainer loop is per-process, so
running the API with several workers or replicas trains once per replica.
Phase 6 shipped that as a documented limitation ("disable training on all but
one worker"), which is a runbook step standing in for a missing feature — and
runbook steps do not survive autoscaling.

The lock is ``SET key token NX EX ttl``: acquire only if absent, and expire
automatically so a replica that dies holding it does not block the work
forever. Release is a compare-and-delete against the holder's own token, so a
slow leader whose lease already expired cannot delete the new leader's lock.

Deliberately *not* a consensus protocol. A single Redis is a single point of
failure and, under partition or failover, two replicas can briefly both believe
they lead. That is acceptable here precisely because the protected work is
tolerant of it: two concurrent training rounds waste CPU and produce two
versioned weight sets, of which the newest wins. Do not reuse this lock for
work where double execution is harmful — for that, use a real fencing token or
a database transaction.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import AsyncIterator

from app.core.logging import get_logger
from app.db.redis import get_redis

logger = get_logger(__name__)

_KEY_PREFIX = "leader"

# Lua so the check and the delete are one atomic step. Read-then-delete from
# the client would let the lease expire between the two, at which point the
# delete removes a lock the caller no longer owns.
_RELEASE_SCRIPT = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
end
return 0
"""


async def acquire(name: str, *, ttl_seconds: int) -> str | None:
    """Try to become leader for ``name``. Returns a release token, or ``None``.

    Returns ``None`` when Redis is unreachable — failing *closed*, unlike the
    cache and rate limiter. Those degrade toward doing the work; this one
    degrades toward not doing it, because the cost of skipping a training round
    is a delay, while the cost of every replica assuming leadership is the
    stampede this exists to prevent.
    """
    token = uuid.uuid4().hex
    try:
        redis = get_redis()
        acquired = await redis.set(f"{_KEY_PREFIX}:{name}", token, nx=True, ex=ttl_seconds)
    except Exception as exc:
        logger.warning("leader_lock_unavailable", lock=name, error=str(exc))
        return None
    return token if acquired else None


async def release(name: str, token: str) -> None:
    """Release the lock, but only if this caller still holds it."""
    try:
        redis = get_redis()
        await redis.eval(_RELEASE_SCRIPT, 1, f"{_KEY_PREFIX}:{name}", token)
    except Exception as exc:
        # Not worth surfacing: the TTL releases it regardless.
        logger.warning("leader_lock_release_failed", lock=name, error=str(exc))


@contextlib.asynccontextmanager
async def elected(name: str, *, ttl_seconds: int) -> AsyncIterator[bool]:
    """Run a block only on the replica that wins the lock.

    Yields True to the leader and False to everyone else, so callers stay a
    plain ``if`` rather than having to handle an exception per replica per
    tick — the non-leader case is the common one, not an error.
    """
    token = await acquire(name, ttl_seconds=ttl_seconds)
    try:
        yield token is not None
    finally:
        if token is not None:
            await release(name, token)
