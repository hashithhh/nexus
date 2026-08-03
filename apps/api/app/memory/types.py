"""Memory record types and the memory-type taxonomy.

The memory system models three cognitively-inspired memory categories, mirroring
the architecture documented in `docs/ARCHITECTURE.md` (episodic / semantic /
procedural; the knowledge-graph tier is out of scope for this milestone):

* **Episodic**   — discrete events, conversations, and actions ("what happened").
* **Semantic**   — facts and learned knowledge ("what is true").
* **Procedural** — skills and learned procedures ("how to do something").

Every record carries a common set of fields (identity, importance, provenance,
timestamps) so retrieval and ranking can treat memories uniformly, while each
specialized record adds the domain fields its memory type requires.

These are pure data models (Pydantic v2) — no persistence concerns live here.
"""

from __future__ import annotations

import enum
import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field


class MemoryType(str, enum.Enum):
    """The three supported memory categories.

    Inherits `str` so values serialize cleanly to JSON and are usable as keys.
    """

    EPISODIC = "episodic"
    SEMANTIC = "semantic"
    PROCEDURAL = "procedural"


def _utcnow() -> datetime:
    """Timezone-aware UTC "now". Centralized so timestamps are consistent."""
    return datetime.now(UTC)


class MemoryRecord(BaseModel):
    """Common contract shared by every memory record.

    `content` is the canonical, human-readable summary of the memory and is the
    primary surface used for retrieval and context building in later milestones.
    Specialized records enrich it with their own domain fields.

    Note: the free-form bag is named `meta`, not `metadata`, because
    `metadata` is a reserved attribute on SQLAlchemy/Pydantic models.
    """

    id: uuid.UUID = Field(default_factory=uuid.uuid4, description="Unique memory identifier.")
    type: MemoryType = Field(..., description="Which memory category this record belongs to.")
    content: str = Field(..., min_length=1, description="Canonical text summary of the memory.")
    importance: float = Field(
        default=0.5,
        ge=0.0,
        le=1.0,
        description="Salience in [0, 1]; used for ranking and retention.",
    )
    tags: list[str] = Field(default_factory=list, description="Free-form labels for filtering.")
    source: str | None = Field(
        default=None, description="Origin of the memory (agent, user, tool)."
    )
    meta: dict[str, Any] = Field(default_factory=dict, description="Unstructured extension bag.")
    created_at: datetime = Field(default_factory=_utcnow, description="First-seen timestamp (UTC).")
    updated_at: datetime = Field(
        default_factory=_utcnow, description="Last-modified timestamp (UTC)."
    )

    def touch(self) -> None:
        """Refresh `updated_at`. Called by the store/service on mutations."""
        self.updated_at = _utcnow()


class EpisodicRecord(MemoryRecord):
    """A discrete event: a conversation turn, an action taken, an observation.

    Episodic memory answers "what happened, involving whom, in what context".
    """

    type: MemoryType = MemoryType.EPISODIC
    event: str = Field(..., min_length=1, description="Short description of what occurred.")
    actors: list[str] = Field(
        default_factory=list, description="Agents/users involved in the event."
    )
    action: str | None = Field(default=None, description="The action that was performed, if any.")
    context: str | None = Field(default=None, description="Surrounding situation or trigger.")


class SemanticRecord(MemoryRecord):
    """A learned fact expressed as a (subject, predicate, object) triple.

    Semantic memory answers "what is true". The triple form keeps facts
    structured and queryable while `content` holds a readable rendering.
    """

    type: MemoryType = MemoryType.SEMANTIC
    subject: str = Field(..., min_length=1, description="The entity the fact is about.")
    predicate: str = Field(..., min_length=1, description="The relationship/attribute.")
    object: str = Field(..., min_length=1, description="The value or target entity.")
    confidence: float = Field(
        default=1.0,
        ge=0.0,
        le=1.0,
        description="How strongly the fact is believed to be true.",
    )


class ProceduralRecord(MemoryRecord):
    """A learned skill or procedure: an ordered sequence of steps.

    Procedural memory answers "how to do something". Preconditions describe the
    required state before running; postconditions describe the resulting state.
    """

    type: MemoryType = MemoryType.PROCEDURAL
    skill: str = Field(..., min_length=1, description="Name of the skill/procedure.")
    steps: list[str] = Field(
        ..., min_length=1, description="Ordered steps that compose the procedure."
    )
    preconditions: list[str] = Field(
        default_factory=list, description="State required before execution."
    )
    postconditions: list[str] = Field(
        default_factory=list, description="State guaranteed after execution."
    )


# Union of all concrete records — convenient for type hints that accept "any memory".
MemoryRecordUnion = EpisodicRecord | SemanticRecord | ProceduralRecord
