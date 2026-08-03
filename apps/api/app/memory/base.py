"""Abstract memory interface (the dependency-inversion seam).

`BaseMemory` is a generic, async abstract base: it is parametrized by the
concrete record type a subsystem handles (e.g. `EpisodicRecord`). This gives
every specialized memory subsystem the same async CRUD contract while
preserving strong, specific typing at the call site — a caller holding an
`EpisodicMemory` knows it yields `EpisodicRecord` instances, not generic dicts.

Design notes
------------
* **Async throughout**: operations are `async` because the backing store is
  async (and future durable backends — Redis, Postgres — are networked). The
  abstract signatures are async so subclasses satisfy Liskov substitution.
* **Generic in `RecordT`**: enforces type precision. Concrete subclasses bind
  `RecordT` to a concrete `MemoryRecord` subtype.
* **Storage-agnostic**: the interface never mentions dicts, SQL, or vectors.
  The implementation is given a `MemoryStore` (see `store.py`).
* **Store via DI**: callers inject the storage backend, making each subsystem
  trivially testable in isolation and swappable later with no changes here.
"""

from __future__ import annotations

import abc
import uuid
from typing import Generic, TypeVar

from app.memory.store import MemoryStore
from app.memory.types import MemoryRecord

# The record type a given memory subsystem deals in. Bounded to MemoryRecord so
# arbitrary objects can't satisfy it. Invariant (RecordT appears in both
# parameter and return positions), so `BaseMemory[Sub]` is not a subtype of
# `BaseMemory[MemoryRecord]` — callers must hold the concrete subsystem.
RecordT = TypeVar("RecordT", bound=MemoryRecord)


class BaseMemory(abc.ABC, Generic[RecordT]):
    """Async CRUD contract for a single memory category.

    Every specialized memory (episodic, semantic, procedural) implements
    `store / retrieve / update / delete` against an injected `MemoryStore`.
    This is the surface the `MemoryService` orchestrator dispatches into; new
    memory categories can be added by subclassing and registering in the service.
    """

    def __init__(self, store: MemoryStore) -> None:
        """Bind a storage backend to this subsystem.

        The store is owned by the caller (typically shared across subsystems by
        `MemoryService`), so a single store instance backs every category.
        """
        self._store = store

    @abc.abstractmethod
    async def store(self, record: RecordT) -> RecordT:
        """Persist a record and return the stored copy.

        Implementations must validate the record's category matches this
        subsystem before delegating to the backend.
        """

    @abc.abstractmethod
    async def retrieve(self, memory_id: uuid.UUID) -> RecordT | None:
        """Return the record with the given id, or `None` if absent."""

    @abc.abstractmethod
    async def update(self, memory_id: uuid.UUID, record: RecordT) -> RecordT | None:
        """Replace the record at `memory_id` with `record`.

        Returns the updated record, or `None` if no record exists with that id.
        """

    @abc.abstractmethod
    async def delete(self, memory_id: uuid.UUID) -> bool:
        """Remove the record. Returns `True` if a record was deleted."""
