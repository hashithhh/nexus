"""Storage backend abstraction + a dictionary-backed reference implementation.

The `MemoryStore` Protocol is the storage seam for the memory layer: subsystems
and the service depend on this abstraction, never on a concrete dict. This lets
us ship a trivial in-memory store now and swap in a durable backend (Redis,
Postgres, a vector store) later without touching any caller.

`InMemoryStore` is a faithful, production-quality implementation of that
contract: thread-safe via an `asyncio.Lock`, defensively copies records in and
out (so callers can mutate their own objects without corrupting store state),
and never raises on missing ids — it returns `None` / `False` instead, matching
the Protocol semantics and keeping call sites branch-free.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Protocol, runtime_checkable

from app.memory.types import MemoryRecord


@runtime_checkable
class MemoryStore(Protocol):
    """Storage contract for the memory layer.

    All operations are async to stay compatible with future networked backends
    (Redis, DB). Implementations MUST NOT raise on missing ids.
    """

    async def add(self, record: MemoryRecord) -> MemoryRecord:
        """Insert a record. The id is the identity; storing twice replaces it."""
        ...

    async def get(self, memory_id: uuid.UUID) -> MemoryRecord | None:
        """Return the record for `memory_id`, or `None` if not present."""
        ...

    async def replace(self, memory_id: uuid.UUID, record: MemoryRecord) -> MemoryRecord | None:
        """Replace the record at `memory_id`. `None` if it does not exist."""
        ...

    async def remove(self, memory_id: uuid.UUID) -> bool:
        """Delete the record. Returns `True` if something was removed."""
        ...

    async def list_all(self) -> list[MemoryRecord]:
        """Return every stored record (order is unspecified)."""
        ...

    async def clear(self) -> int:
        """Drop everything. Returns the number of records removed."""
        ...


class InMemoryStore:
    """Dictionary-backed `MemoryStore`.

    Not safe to share across OS processes, but fully safe within a single
    asyncio event loop. Suitable for development, testing, and as the reference
    for the Protocol; production should inject a durable implementation.
    """

    def __init__(self) -> None:
        self._records: dict[uuid.UUID, MemoryRecord] = {}
        # A single lock guards all mutations. Async to compose without blocking
        # the event loop; contention is negligible for an in-process dict.
        self._lock = asyncio.Lock()

    async def add(self, record: MemoryRecord) -> MemoryRecord:
        async with self._lock:
            # Store a defensive copy so the caller's object and store state can
            # diverge safely; later edits to the caller's instance won't leak in.
            stored = record.model_copy(deep=True)
            self._records[stored.id] = stored
            return stored.model_copy(deep=True)

    async def get(self, memory_id: uuid.UUID) -> MemoryRecord | None:
        async with self._lock:
            record = self._records.get(memory_id)
            return record.model_copy(deep=True) if record is not None else None

    async def replace(self, memory_id: uuid.UUID, record: MemoryRecord) -> MemoryRecord | None:
        async with self._lock:
            if memory_id not in self._records:
                return None
            # Re-key onto the requested id so an update can't silently relocate
            # a record by passing a mismatched id field.
            updated = record.model_copy(deep=True)
            updated.id = memory_id
            updated.touch()
            self._records[memory_id] = updated
            return updated.model_copy(deep=True)

    async def remove(self, memory_id: uuid.UUID) -> bool:
        async with self._lock:
            return self._records.pop(memory_id, None) is not None

    async def list_all(self) -> list[MemoryRecord]:
        async with self._lock:
            return [r.model_copy(deep=True) for r in self._records.values()]

    async def clear(self) -> int:
        async with self._lock:
            count = len(self._records)
            self._records.clear()
            return count
