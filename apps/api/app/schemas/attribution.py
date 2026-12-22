"""Attribution read API schemas (Phase 6).

Read-only projections over the measurement tables. Every claim carries its
span in the answer text plus the chunks measured to have caused it, ordered by
causal score.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field

from app.schemas.common import APIModel


class AttributionStatus(APIModel):
    status: Literal["pending", "running", "completed", "failed", "none"]


class AttributionSource(APIModel):
    """A retrieved chunk that contributed to a claim."""

    retrieval_id: uuid.UUID
    chunk_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    filename: str | None = None
    page_start: int | None = Field(default=None, description="First PDF page of the chunk")
    page_end: int | None = None
    excerpt: str = Field(description="Snapshot of the chunk text at answer time")
    rank: int = Field(description="0 = strongest cause for this claim")
    causal_score: float
    necessity: float = Field(description="Support lost when this chunk is removed (leave-one-out)")
    sufficiency: float = Field(description="Support this chunk provides alone")


class ClaimEvidence(APIModel):
    """The source text a verdict rests on."""

    text: str
    filename: str | None = None
    document_id: uuid.UUID | None = None
    chunk_id: uuid.UUID | None = None
    page_start: int | None = None
    page_end: int | None = None


class AttributionClaimOut(APIModel):
    """One claim from the answer with its measured causes."""

    claim_index: int
    text: str
    char_start: int
    char_end: int
    support_score: float
    supported: bool = Field(description="True when the verdict is 'supported'")
    verdict: Literal["supported", "contradicted", "not_found"]
    checked_by: Literal["entailment", "lexical"] = Field(
        description="'entailment' reads for meaning; 'lexical' only compares words and numbers"
    )
    confidence: float | None = None
    evidence: ClaimEvidence | None = Field(
        default=None, description="Source text that supports or contradicts the claim"
    )
    sources: list[AttributionSource] = Field(default_factory=list)


class AttributionResponse(APIModel):
    """Full attribution for one agent turn."""

    run_id: uuid.UUID
    message_id: uuid.UUID
    status: str
    route: str
    query: str
    answer: str
    created_at: datetime
    completed_at: datetime | None = None
    claims: list[AttributionClaimOut] = Field(default_factory=list)
    unsupported_claim_count: int = Field(
        default=0, description="Claims that are contradicted or not found"
    )
    contradicted_claim_count: int = 0
