"""Per-backend admission: a concurrency limit with a bounded FIFO queue.

`max_concurrency` requests generate at once; up to `max_queue` more wait. A
request arriving when both are full is refused immediately (`QueueFull`), so
the gateway can try another backend or answer 429 instead of letting latency
grow without bound. A queued request that waits longer than the timeout gives
up (`QueueTimeout`).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager


class QueueFull(Exception):
    """No free slot and no room left in the queue."""


class QueueTimeout(Exception):
    """Waited for a slot longer than the allowed time."""


class Admission:
    def __init__(self, max_concurrency: int, max_queue: int) -> None:
        self.max_concurrency = max_concurrency
        self.max_queue = max_queue
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self.waiting = 0
        self.in_flight = 0

    def load(self) -> float:
        """Outstanding requests per slot: 0 idle, 1 every slot busy, >1 queueing."""
        return (self.in_flight + self.waiting) / self.max_concurrency

    def has_room(self) -> bool:
        return self.in_flight < self.max_concurrency or self.waiting < self.max_queue

    @asynccontextmanager
    async def slot(self, timeout: float) -> AsyncIterator[float]:
        """Hold a generation slot; yields how long the request queued (seconds)."""
        if not self.has_room():
            raise QueueFull
        started = time.monotonic()
        self.waiting += 1
        try:
            async with asyncio.timeout(timeout):
                await self._semaphore.acquire()
        except TimeoutError:
            raise QueueTimeout from None
        finally:
            self.waiting -= 1
        self.in_flight += 1
        try:
            yield time.monotonic() - started
        finally:
            self.in_flight -= 1
            self._semaphore.release()
