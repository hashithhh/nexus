"""Semantic memory subsystem.

Semantic memory holds learned facts and world knowledge expressed as
(subject, predicate, object) triples. It answers "what is true".

Like the other subsystems, this is a type-safe adapter over the shared
`MemoryStore`: it validates record category then delegates CRUD. The triple
form on `SemanticRecord` keeps facts structured and queryable for later
retrieval milestones, while `content` carries a readable rendering.
"""

from __future__ import annotations

import uuid

from app.memory.base import BaseMemory
from app.memory.store import MemoryStore
from app.memory.types import SemanticRecord


class SemanticMemory(BaseMemory[SemanticRecord]):
    """CRUD facade scoped to semantic records."""

    def __init__(self, store: MemoryStore) -> None:
        super().__init__(store)

    async def store(self, record: SemanticRecord) -> SemanticRecord:
        """Persist a semantic record.

        Raises a `TypeError` if a record of another memory category is passed.
        """
        if record.type.value != "semantic":
            raise TypeError(
                f"SemanticMemory only accepts semantic records; got {record.type.value!r}"
            )
        return await self._store.add(record)  # type: ignore[return-value]

    async def retrieve(self, memory_id: uuid.UUID) -> SemanticRecord | None:
        result = await self._store.get(memory_id)
        if result is None or result.type.value != "semantic":
            return None
        return result  # type: ignore[return-value]

    async def update(self, memory_id: uuid.UUID, record: SemanticRecord) -> SemanticRecord | None:
        if record.type.value != "semantic":
            raise TypeError(
                f"SemanticMemory only accepts semantic records; got {record.type.value!r}"
            )
        result = await self._store.replace(memory_id, record)
        if result is None or result.type.value != "semantic":
            return None
        return result  # type: ignore[return-value]

    async def delete(self, memory_id: uuid.UUID) -> bool:
        return await self._store.remove(memory_id)
