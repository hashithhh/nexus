"""Procedural memory subsystem.

Procedural memory holds learned skills and procedures: ordered sequences of
steps, with optional preconditions and postconditions. It answers
"how to do something".

Same adapter pattern as the other subsystems: validate category, delegate CRUD
to the shared `MemoryStore`. The step list on `ProceduralRecord` keeps skills
structured for later execution / retrieval milestones.
"""

from __future__ import annotations

import uuid

from app.memory.base import BaseMemory
from app.memory.store import MemoryStore
from app.memory.types import ProceduralRecord


class ProceduralMemory(BaseMemory[ProceduralRecord]):
    """CRUD facade scoped to procedural records."""

    def __init__(self, store: MemoryStore) -> None:
        super().__init__(store)

    async def store(self, record: ProceduralRecord) -> ProceduralRecord:
        """Persist a procedural record.

        Raises a `TypeError` if a record of another memory category is passed.
        """
        if record.type.value != "procedural":
            raise TypeError(
                f"ProceduralMemory only accepts procedural records; got {record.type.value!r}"
            )
        return await self._store.add(record)  # type: ignore[return-value]

    async def retrieve(self, memory_id: uuid.UUID) -> ProceduralRecord | None:
        result = await self._store.get(memory_id)
        if result is None or result.type.value != "procedural":
            return None
        return result  # type: ignore[return-value]

    async def update(
        self, memory_id: uuid.UUID, record: ProceduralRecord
    ) -> ProceduralRecord | None:
        if record.type.value != "procedural":
            raise TypeError(
                f"ProceduralMemory only accepts procedural records; got {record.type.value!r}"
            )
        result = await self._store.replace(memory_id, record)
        if result is None or result.type.value != "procedural":
            return None
        return result  # type: ignore[return-value]

    async def delete(self, memory_id: uuid.UUID) -> bool:
        return await self._store.remove(memory_id)
