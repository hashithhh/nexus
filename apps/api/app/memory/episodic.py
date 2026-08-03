"""Episodic memory subsystem.

Episodic memory captures discrete, time-stamped experiences: conversation
turns, actions an agent took, observations, and events. It answers
"what happened, involving whom, in what context".

This module is a thin, type-safe adapter over the shared `MemoryStore`: it
validates that records belong to the episodic category and then delegates CRUD
to the backend. Keeping it focused on validation + delegation means the store
can be swapped without rewriting domain logic.
"""

from __future__ import annotations

import uuid

from app.memory.base import BaseMemory
from app.memory.store import MemoryStore
from app.memory.types import EpisodicRecord


class EpisodicMemory(BaseMemory[EpisodicRecord]):
    """CRUD facade scoped to episodic records."""

    def __init__(self, store: MemoryStore) -> None:
        super().__init__(store)

    async def store(self, record: EpisodicRecord) -> EpisodicRecord:
        """Persist an episodic record.

        Raises a `TypeError` if a record of another memory category is passed —
        this guard keeps each subsystem single-category at the type level.
        """
        if record.type.value != "episodic":
            raise TypeError(
                f"EpisodicMemory only accepts episodic records; got {record.type.value!r}"
            )
        return await self._store.add(record)  # type: ignore[return-value]

    async def retrieve(self, memory_id: uuid.UUID) -> EpisodicRecord | None:
        result = await self._store.get(memory_id)
        if result is None or result.type.value != "episodic":
            return None
        return result  # type: ignore[return-value]

    async def update(self, memory_id: uuid.UUID, record: EpisodicRecord) -> EpisodicRecord | None:
        if record.type.value != "episodic":
            raise TypeError(
                f"EpisodicMemory only accepts episodic records; got {record.type.value!r}"
            )
        result = await self._store.replace(memory_id, record)
        if result is None or result.type.value != "episodic":
            return None
        return result  # type: ignore[return-value]

    async def delete(self, memory_id: uuid.UUID) -> bool:
        return await self._store.remove(memory_id)
