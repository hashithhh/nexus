"""Attribution router — reading per-turn evidence measurements.

The per-turn endpoint is strictly a read path over what the off-request-path
measurement layer already computed: no analysis is triggered there, so it never
pays the cost of attribution. Runs are owner-scoped; a run belonging to another
user reads as absent rather than forbidden, so turn ids are not enumerable.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser
from app.core.exceptions import NotFoundError
from app.db.session import get_db
from app.models.attribution import (
    AttributionClaim,
    AttributionEdge,
    AttributionRetrieval,
    AttributionRun,
)
from app.models.job import Job
from app.models.user import User
from app.schemas.attribution import (
    AttributionClaimOut,
    AttributionResponse,
    AttributionSource,
    AttributionStatus,
    ClaimEvidence,
)

router = APIRouter(prefix="/attribution", tags=["attribution"])


def _latest_owned_run(message_id: uuid.UUID, user_id: uuid.UUID) -> Select[tuple[AttributionRun]]:
    return (
        select(AttributionRun)
        .where(AttributionRun.message_id == message_id, AttributionRun.user_id == user_id)
        .order_by(AttributionRun.created_at.desc())
        .limit(1)
    )


@router.get("/{message_id}/status", response_model=AttributionStatus)
async def get_attribution_status(
    message_id: uuid.UUID,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> AttributionStatus:
    """Return the latest measurement state without loading answer or evidence text."""
    # Durable workers mark the job running while the run itself stays pending.
    running = (
        select(Job.id)
        .where(
            Job.owner_id == current_user.id,
            Job.kind == "attribution",
            Job.run_id == AttributionRun.id,
            Job.state == "running",
        )
        .exists()
    )
    stmt = _latest_owned_run(message_id, current_user.id).with_only_columns(
        AttributionRun.status, running
    )
    row = (await db.execute(stmt)).one_or_none()
    if row is None:
        return AttributionStatus(status="none")
    status, active = row
    if status == "pending":
        return AttributionStatus(status="running" if active else "pending")
    if status == "cancelled":
        return AttributionStatus(status="failed")
    return AttributionStatus.model_validate({"status": status})


async def _load_owned_run(
    db: AsyncSession, message_id: uuid.UUID, user_id: uuid.UUID
) -> AttributionRun:
    """Most recent completed run for a turn the caller owns, or 404.

    Foreign runs read as absent rather than forbidden, so turn ids stay
    non-enumerable. The status route applies the same rule by reporting
    "none". Both build on _latest_owned_run so the owner filter has one home.
    """
    run = await db.scalar(
        _latest_owned_run(message_id, user_id).where(AttributionRun.status == "completed")
    )
    if run is None:
        raise NotFoundError("Attribution not found", message_id=str(message_id))
    return run


@router.get("/{message_id}", response_model=AttributionResponse)
async def get_attribution(
    message_id: uuid.UUID,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> AttributionResponse:
    """Return the causal attribution for one agent turn.

    When a turn has been measured more than once, the most recent run wins.
    """
    run = await _load_owned_run(db, message_id, current_user.id)

    retrievals = {
        row.id: row
        for row in (
            await db.execute(
                select(AttributionRetrieval).where(AttributionRetrieval.run_id == run.id)
            )
        )
        .scalars()
        .all()
    }

    claims = (
        (
            await db.execute(
                select(AttributionClaim)
                .where(AttributionClaim.run_id == run.id)
                .order_by(AttributionClaim.claim_index)
            )
        )
        .scalars()
        .all()
    )

    edges_by_claim: dict[uuid.UUID, list[AttributionEdge]] = {}
    if claims:
        edges = (
            (
                await db.execute(
                    select(AttributionEdge)
                    .where(AttributionEdge.claim_id.in_([c.id for c in claims]))
                    .order_by(AttributionEdge.rank)
                )
            )
            .scalars()
            .all()
        )
        for edge in edges:
            edges_by_claim.setdefault(edge.claim_id, []).append(edge)

    claim_payloads: list[AttributionClaimOut] = []
    for claim in claims:
        sources: list[AttributionSource] = []
        for edge in edges_by_claim.get(claim.id, []):
            retrieval = retrievals.get(edge.retrieval_id)
            if retrieval is None:
                continue
            sources.append(
                AttributionSource(
                    retrieval_id=retrieval.id,
                    chunk_id=retrieval.chunk_id,
                    document_id=retrieval.document_id,
                    filename=retrieval.document_title,
                    page_start=retrieval.page_start,
                    page_end=retrieval.page_end,
                    excerpt=retrieval.content[:400],
                    rank=edge.rank,
                    causal_score=edge.causal_score,
                    necessity=edge.necessity,
                    sufficiency=edge.sufficiency,
                )
            )
        quoted = (
            retrievals.get(claim.evidence_retrieval_id) if claim.evidence_retrieval_id else None
        )
        claim_payloads.append(
            AttributionClaimOut(
                claim_index=claim.claim_index,
                text=claim.text,
                char_start=claim.char_start,
                char_end=claim.char_end,
                support_score=claim.support_score,
                supported=claim.supported,
                verdict=claim.verdict,
                checked_by=claim.checked_by,
                confidence=claim.confidence,
                evidence=None
                if claim.evidence is None or quoted is None
                else ClaimEvidence(
                    text=claim.evidence,
                    filename=quoted.document_title,
                    document_id=quoted.document_id,
                    chunk_id=quoted.chunk_id,
                    page_start=quoted.page_start,
                    page_end=quoted.page_end,
                ),
                sources=sources,
            )
        )

    return AttributionResponse(
        run_id=run.id,
        message_id=run.message_id,
        status=run.status,
        route=run.route,
        query=run.query,
        answer=run.answer,
        created_at=run.created_at,
        completed_at=run.completed_at,
        claims=claim_payloads,
        unsupported_claim_count=sum(1 for c in claim_payloads if not c.supported),
        contradicted_claim_count=sum(1 for c in claim_payloads if c.verdict == "contradicted"),
    )
