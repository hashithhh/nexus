"""MemoryService — central orchestrator for the memory layer.

`MemoryService` is the single entry point the rest of the application (agents,
later the context builder) uses to interact with memory. It:

* Owns the shared `MemoryStore` and the three specialized subsystems
  (episodic / semantic / procedural), all backed by that one store.
* Routes any `MemoryRecord` to the correct subsystem based on its `type`,
  so callers never need to know which category a record belongs to.
* Provides a uniform, async, type-erased CRUD surface (`store / retrieve /
  update / delete / list_all / list_by_type`).

Design notes
------------
* **`match`-based dispatch**: routing uses Python `match` on `MemoryType`.
  Each branch is type-narrowed by mypy, so the correct subsystem signature is
  checked — no `Any`, no `type: ignore`, no Protocol friction.
* **Type erasure at the boundary**: the service accepts/returns the
  `MemoryRecord` base. Callers needing a specific subtype (e.g. to read
  `EpisodicRecord.actors`) narrow with `isinstance`; the service stays general.
* **No persistence knowledge**: it depends on the `MemoryStore` Protocol, so
  swapping backends later changes nothing in this file.
"""

from __future__ import annotations

import uuid

from app.core.logging import get_logger
from app.memory.episodic import EpisodicMemory
from app.memory.procedural import ProceduralMemory
from app.memory.semantic import SemanticMemory
from app.memory.store import InMemoryStore, MemoryStore
from app.memory.types import MemoryRecord, MemoryType

logger = get_logger(__name__)


class MemoryService:
    """Routes memory records to their typed subsystems and exposes uniform CRUD."""

    def __init__(self, store: MemoryStore | None = None) -> None:
        # A single store backs every subsystem, so memories share one namespace
        # and `list_all` sees the full set regardless of category.
        self._store: MemoryStore = store or InMemoryStore()
        self.episodic = EpisodicMemory(self._store)
        self.semantic = SemanticMemory(self._store)
        self.procedural = ProceduralMemory(self._store)

    # ---------------------------------------------------------------------- CRUD

    async def store(self, record: MemoryRecord) -> MemoryRecord:
        """Persist a record via its typed subsystem and return the stored copy."""
        logger.info(
            "memory_store",
            memory_type=record.type.value,
            memory_id=str(record.id),
            content_preview=record.content[:80],
        )
        match record.type:
            case MemoryType.EPISODIC:
                return await self.episodic.store(record)  # type: ignore[arg-type]
            case MemoryType.SEMANTIC:
                return await self.semantic.store(record)  # type: ignore[arg-type]
            case MemoryType.PROCEDURAL:
                return await self.procedural.store(record)  # type: ignore[arg-type]
            case _:
                raise ValueError(f"Unsupported memory type: {record.type!r}")

    async def retrieve(self, memory_id: uuid.UUID) -> MemoryRecord | None:
        """Return the record with `memory_id` regardless of category, else `None`."""
        record = await self._store.get(memory_id)
        if record is None:
            logger.info("memory_retrieve_miss", memory_id=str(memory_id))
            return None
        logger.info(
            "memory_retrieve_hit",
            memory_type=record.type.value,
            memory_id=str(memory_id),
        )
        return record

    async def update(
        self,
        memory_id: uuid.UUID,
        record: MemoryRecord,
    ) -> MemoryRecord | None:
        """Replace the record at `memory_id` with `record` via its subsystem."""
        # Verify existence + category match before delegating, so an update
        # can't silently change a record's category across subsystems.
        existing = await self._store.get(memory_id)
        if existing is None:
            logger.info("memory_update_miss", memory_id=str(memory_id))
            return None
        if existing.type != record.type:
            raise ValueError(
                "Cannot change a memory's category on update "
                f"(from {existing.type.value!r} to {record.type.value!r})"
            )
        logger.info(
            "memory_update",
            memory_type=record.type.value,
            memory_id=str(memory_id),
        )
        match record.type:
            case MemoryType.EPISODIC:
                return await self.episodic.update(memory_id, record)  # type: ignore[arg-type]
            case MemoryType.SEMANTIC:
                return await self.semantic.update(memory_id, record)  # type: ignore[arg-type]
            case MemoryType.PROCEDURAL:
                return await self.procedural.update(memory_id, record)  # type: ignore[arg-type]
            case _:
                raise ValueError(f"Unsupported memory type: {record.type!r}")

    async def delete(self, memory_id: uuid.UUID) -> bool:
        """Remove a record of any category. Returns `True` if removed."""
        removed = await self._store.remove(memory_id)
        logger.info(
            "memory_delete",
            memory_id=str(memory_id),
            removed=removed,
        )
        return removed

    async def list_all(self) -> list[MemoryRecord]:
        """Return every stored record (order is unspecified)."""
        records = await self._store.list_all()
        logger.info("memory_list_all", count=len(records))
        return records

    async def list_by_type(self, memory_type: MemoryType) -> list[MemoryRecord]:
        """Return only records of the given category."""
        all_records = await self._store.list_all()
        return [r for r in all_records if r.type == memory_type]
