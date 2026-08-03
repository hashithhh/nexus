"""Memory evolution — keeps the memory store consistent over time.

Every extracted candidate is reconciled against what is already stored before
anything is written, so the store converges instead of accumulating noise:

* **duplicate**     → skip the write; refresh the stored memory's importance
  and freshness so repetition strengthens a memory instead of cloning it.
* **contradiction** → a candidate in the same *exclusive* slot (name, location,
  employer, ...) supersedes the stored value: the old content is overwritten
  in place, preserving the memory's id and history.
* **merge**         → near-identical semantic content is merged into the
  existing row, keeping the more specific content and the higher importance.
* **decay**         → memories whose decayed importance falls below a floor
  (and that haven't been touched recently) are pruned.

The engine mutates memories only through `PersistentMemoryService`, so all
embedding/pgvector handling stays in one place.
"""

from __future__ import annotations

import enum
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from app.core.config import get_settings
from app.core.logging import get_logger
from app.memory.extraction import ExtractedMemory
from app.memory.persistent import PersistentMemoryService
from app.models.rag import Memory

logger = get_logger(__name__)


class EvolutionAction(str, enum.Enum):
    """What the engine decided to do with a candidate memory."""

    CREATED = "created"
    UPDATED = "updated"  # contradiction resolved: newer value supersedes older
    MERGED = "merged"  # near-duplicate folded into an existing memory
    SKIPPED = "skipped"  # exact/near-exact duplicate, nothing new to store


@dataclass(frozen=True)
class EvolutionResult:
    action: EvolutionAction
    memory: Memory


class MemoryEvolutionEngine:
    """Reconciles new memory candidates against the persisted store."""

    def __init__(
        self,
        service: PersistentMemoryService,
        *,
        duplicate_threshold: float | None = None,
        merge_threshold: float | None = None,
    ) -> None:
        settings = get_settings()
        self.service = service
        self.duplicate_threshold = (
            duplicate_threshold
            if duplicate_threshold is not None
            else settings.memory_duplicate_threshold
        )
        self.merge_threshold = (
            merge_threshold if merge_threshold is not None else settings.memory_merge_threshold
        )

    async def reconcile(
        self,
        candidate: ExtractedMemory,
        owner_id: uuid.UUID | None,
    ) -> EvolutionResult:
        """Decide whether the candidate creates, updates, merges, or is skipped."""
        matches = await self.service.search_memories(
            query=candidate.content,
            owner_id=owner_id,
            top_k=5,
            score_threshold=0.0,
        )

        candidate_tokens = _tokenize(candidate.content)
        for match in matches:
            existing = match.memory
            existing_meta = existing.memory_metadata or {}
            same_content = _normalize(existing.content) == _normalize(candidate.content)

            # 1. Duplicate — nothing new; strengthen the existing memory instead.
            if same_content or match.score >= self.duplicate_threshold:
                memory = await self._refresh(existing, candidate)
                logger.info(
                    "memory_evolution_skip_duplicate",
                    memory_id=str(existing.id),
                    similarity=round(match.score, 3),
                )
                return EvolutionResult(EvolutionAction.SKIPPED, memory)

            same_slot = candidate.slot is not None and existing_meta.get("slot") == candidate.slot
            token_overlap = _jaccard(candidate_tokens, _tokenize(existing.content))

            # 2. Contradiction — exclusive slots are single-valued ("User lives
            #    in Berlin" vs "User lives in Madrid"): the newer value wins.
            #    Non-exclusive slots supersede only when the statements are
            #    mostly the same words (same claim, different value).
            if same_slot and (candidate.exclusive or token_overlap >= 0.5):
                memory = await self._overwrite(existing, candidate)
                logger.info(
                    "memory_evolution_update_contradiction",
                    memory_id=str(existing.id),
                    slot=candidate.slot,
                )
                return EvolutionResult(EvolutionAction.UPDATED, memory)

            # 3. Merge — semantically near-identical without a shared slot.
            if match.score >= self.merge_threshold:
                memory = await self._merge(existing, candidate)
                logger.info(
                    "memory_evolution_merge",
                    memory_id=str(existing.id),
                    similarity=round(match.score, 3),
                )
                return EvolutionResult(EvolutionAction.MERGED, memory)

        # 4. Genuinely new information.
        memory = await self.service.create_memory(
            content=candidate.content,
            memory_type=candidate.memory_type.value,
            owner_id=owner_id,
            metadata=self._candidate_metadata(candidate),
            importance=candidate.importance_score,
        )
        logger.info("memory_evolution_create", memory_id=str(memory.id))
        return EvolutionResult(EvolutionAction.CREATED, memory)

    async def prune_stale(self, owner_id: uuid.UUID | None) -> int:
        """Basic decay: delete old memories whose decayed importance is negligible.

        Effective importance halves every `memory_decay_half_life_days` since the
        memory was last useful (accessed or updated). Memories younger than
        `memory_decay_min_age_days` are never pruned, whatever their importance.
        """
        settings = get_settings()
        now = datetime.now(UTC)
        memories, _ = await self.service.list_memories(owner_id=owner_id, limit=1000)
        pruned = 0
        for memory in memories:
            last_useful = memory.last_accessed_at or memory.updated_at or memory.created_at
            if last_useful is None:
                continue
            if last_useful.tzinfo is None:
                last_useful = last_useful.replace(tzinfo=UTC)
            age_days = (now - last_useful).total_seconds() / 86_400.0
            if age_days < settings.memory_decay_min_age_days:
                continue
            importance = float((memory.memory_metadata or {}).get("importance", 0.5))
            effective = importance * 0.5 ** (age_days / settings.memory_decay_half_life_days)
            if effective < settings.memory_decay_prune_floor:
                await self.service.delete_memory(memory.id, owner_id=owner_id)
                pruned += 1
        if pruned:
            logger.info("memory_evolution_pruned", count=pruned)
        return pruned

    # ------------------------------------------------------------------ actions

    async def _refresh(self, existing: Memory, candidate: ExtractedMemory) -> Memory:
        """Repetition strengthens: raise importance to the max of old and new."""
        current = float((existing.memory_metadata or {}).get("importance", 0.5))
        return await self.service.update_memory(
            existing.id,
            metadata={"last_reinforced_at": datetime.now(UTC).isoformat()},
            importance=max(current, candidate.importance_score),
        )

    async def _overwrite(self, existing: Memory, candidate: ExtractedMemory) -> Memory:
        """Newer information supersedes the old value in place (id preserved)."""
        current = float((existing.memory_metadata or {}).get("importance", 0.5))
        previous = existing.content
        return await self.service.update_memory(
            existing.id,
            content=candidate.content,
            memory_type=candidate.memory_type.value,
            metadata={
                **self._candidate_metadata(candidate),
                "superseded_content": previous[:500],
                "superseded_at": datetime.now(UTC).isoformat(),
            },
            importance=max(current, candidate.importance_score),
        )

    async def _merge(self, existing: Memory, candidate: ExtractedMemory) -> Memory:
        """Fold a near-duplicate in, keeping the more specific phrasing."""
        current = float((existing.memory_metadata or {}).get("importance", 0.5))
        richer = (
            candidate.content
            if len(candidate.content) > len(existing.content)
            else existing.content
        )
        return await self.service.update_memory(
            existing.id,
            content=richer,
            metadata={"merged_at": datetime.now(UTC).isoformat()},
            importance=max(current, candidate.importance_score),
        )

    def _candidate_metadata(self, candidate: ExtractedMemory) -> dict:
        return {
            "tags": candidate.tags,
            "slot": candidate.slot,
            "occurred_at": candidate.occurred_at.isoformat(),
            **candidate.meta,
        }


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _tokenize(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)
