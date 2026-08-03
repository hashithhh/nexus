"""Phase 7 — cluster leader election.

The lock's whole job is "exactly one replica does this", so the load-bearing
test is `test_only_one_of_many_replicas_wins`. The second most important is
`test_a_stale_holder_cannot_release_the_new_leaders_lock`: a naive
get-then-delete release lets a leader whose lease already expired delete the
lock its successor is holding, which silently reintroduces the double-execution
the lock was added to prevent.
"""

from __future__ import annotations

import pytest

from app.core import leader


class FakeRedis:
    """SET NX EX plus enough EVAL to run the compare-and-delete release."""

    def __init__(self, *, explode: bool = False) -> None:
        self.data: dict[str, str] = {}
        self.explode = explode

    async def set(self, key: str, value: str, nx: bool = False, ex: int | None = None):
        if self.explode:
            raise ConnectionError("redis is down")
        if nx and key in self.data:
            return None
        self.data[key] = value
        return True

    async def eval(self, _script: str, _numkeys: int, key: str, token: str) -> int:
        if self.explode:
            raise ConnectionError("redis is down")
        if self.data.get(key) == token:
            del self.data[key]
            return 1
        return 0


@pytest.fixture
def fake_redis(monkeypatch):
    store = FakeRedis()
    monkeypatch.setattr(leader, "get_redis", lambda: store)
    return store


@pytest.mark.asyncio
async def test_only_one_of_many_replicas_wins(fake_redis) -> None:
    tokens = [await leader.acquire("job", ttl_seconds=60) for _ in range(5)]

    winners = [t for t in tokens if t is not None]

    assert len(winners) == 1, "exactly one replica may hold the lock"


@pytest.mark.asyncio
async def test_releasing_lets_the_next_replica_take_over(fake_redis) -> None:
    token = await leader.acquire("job", ttl_seconds=60)
    assert await leader.acquire("job", ttl_seconds=60) is None

    await leader.release("job", token)

    assert await leader.acquire("job", ttl_seconds=60) is not None


@pytest.mark.asyncio
async def test_a_stale_holder_cannot_release_the_new_leaders_lock(fake_redis) -> None:
    """The reason release is a compare-and-delete rather than a delete.

    A leader whose lease expired mid-run is still holding an old token. If it
    could delete unconditionally, it would free the lock its successor is
    actively using — and two replicas would run the protected work at once.
    """
    stale_token = await leader.acquire("job", ttl_seconds=60)
    # Lease expires and a different replica takes over.
    fake_redis.data.clear()
    new_token = await leader.acquire("job", ttl_seconds=60)

    await leader.release("job", stale_token)

    assert fake_redis.data.get("leader:job") == new_token, "successor still holds it"


@pytest.mark.asyncio
async def test_locks_are_independent_per_name(fake_redis) -> None:
    assert await leader.acquire("training", ttl_seconds=60) is not None
    assert await leader.acquire("cleanup", ttl_seconds=60) is not None


@pytest.mark.asyncio
async def test_the_lock_fails_closed_when_redis_is_down(monkeypatch) -> None:
    """Opposite of the cache and limiter, on purpose.

    Those degrade toward doing the work. This degrades toward *not* doing it:
    a delayed round costs nothing, whereas every replica assuming leadership is
    the stampede the lock exists to prevent.
    """
    monkeypatch.setattr(leader, "get_redis", lambda: FakeRedis(explode=True))

    assert await leader.acquire("job", ttl_seconds=60) is None


@pytest.mark.asyncio
async def test_elected_yields_true_to_one_and_false_to_the_rest(fake_redis) -> None:
    async with leader.elected("job", ttl_seconds=60) as is_leader:
        assert is_leader is True
        async with leader.elected("job", ttl_seconds=60) as also_leader:
            assert also_leader is False, "a second replica must not be elected"

    # The context manager released on exit, so the next caller can win.
    async with leader.elected("job", ttl_seconds=60) as next_leader:
        assert next_leader is True


@pytest.mark.asyncio
async def test_elected_releases_even_when_the_body_raises(fake_redis) -> None:
    """A crash inside the protected block must not strand the lock."""
    with pytest.raises(RuntimeError):
        async with leader.elected("job", ttl_seconds=60) as is_leader:
            assert is_leader is True
            raise RuntimeError("work blew up")

    async with leader.elected("job", ttl_seconds=60) as is_leader:
        assert is_leader is True
