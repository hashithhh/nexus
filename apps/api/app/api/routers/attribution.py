"""Attribution router — reading measurements, and operating the learner.

The per-turn endpoint is strictly a read path over what the off-request-path
measurement layer already computed: no analysis is triggered there, so it never
pays the cost of attribution. Runs are owner-scoped; a run belonging to another
user reads as absent rather than forbidden, so turn ids are not enumerable.

The ``/recalibration`` endpoints are the operator surface over the learning
loop — inspect what has been measured and trained, or force a round without
waiting for the periodic trainer. They act on process-wide state, not the
caller's own data, so they require admin.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, RequireAdmin
from app.attribution.benchmark import run_benchmark
from app.attribution.recalibration import (
    RecalibrationLearner,
    load_active_weights,
    load_document_priors,
)
from app.attribution.replay import DEFAULT_TOP_K, replay_retrievals
from app.core.config import get_settings
from app.core.exceptions import NotFoundError
from app.db.session import get_db
from app.models.attribution import (
    AttributionClaim,
    AttributionEdge,
    AttributionRetrieval,
    AttributionRun,
)
from app.models.recalibration import RetrievalDocumentPrior, RetrievalWeightSet
from app.models.user import User
from app.schemas.attribution import (
    AttributionClaimOut,
    AttributionResponse,
    AttributionSource,
    BenchmarkOut,
    RankingScoreOut,
    RecalibrationStatus,
    RecalibrationWeightsOut,
    ReplayEntryOut,
    ReplayOut,
    TrainingRunOut,
)

router = APIRouter(prefix="/attribution", tags=["attribution"])


@router.get("/recalibration/status", response_model=RecalibrationStatus)
async def recalibration_status(
    _admin: User = RequireAdmin,
    db: AsyncSession = Depends(get_db),
) -> RecalibrationStatus:
    """Report what the learner has measured, trained, and whether it is live."""
    settings = get_settings()
    active = (
        await db.execute(
            select(RetrievalWeightSet)
            .where(RetrievalWeightSet.active.is_(True))
            .order_by(RetrievalWeightSet.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    measured = (
        await db.execute(
            select(func.count(AttributionRetrieval.id))
            .join(AttributionRun, AttributionRun.id == AttributionRetrieval.run_id)
            .where(AttributionRun.status == "completed")
        )
    ).scalar() or 0
    priors = (await db.execute(select(func.count(RetrievalDocumentPrior.id)))).scalar() or 0

    return RecalibrationStatus(
        training_enabled=settings.recalibration_training_enabled,
        applying_enabled=settings.recalibration_enabled,
        blend_weight=settings.recalibration_blend_weight,
        min_samples=settings.recalibration_min_samples,
        measured_samples=int(measured),
        document_priors=int(priors),
        active_weights=(RecalibrationWeightsOut.model_validate(active) if active else None),
    )


@router.get("/recalibration/benchmark", response_model=BenchmarkOut)
async def recalibration_benchmark(
    top_k: int = DEFAULT_TOP_K,
    _admin: User = RequireAdmin,
    db: AsyncSession = Depends(get_db),
) -> BenchmarkOut:
    """Score current ranking against the ranking those turns actually saw.

    The evidence that the learning loop works, or the evidence that it does
    not. Read-only and LLM-free: it replays stored measurements, so it can be
    run as often as wanted and always answers about real traffic.
    """
    report = await run_benchmark(db, top_k=max(1, top_k))
    return BenchmarkOut(
        weights_version=report.weights_version,
        applied=report.applied,
        top_k=report.top_k,
        runs_evaluated=report.runs_evaluated,
        runs_skipped=report.runs_skipped,
        contributors_total=report.contributors_total,
        baseline=RankingScoreOut(
            precision_at_k=report.baseline.precision_at_k,
            mrr=report.baseline.mrr,
            mean_contributor_rank=report.baseline.mean_contributor_rank,
        ),
        recalibrated=RankingScoreOut(
            precision_at_k=report.recalibrated.precision_at_k,
            mrr=report.recalibrated.mrr,
            mean_contributor_rank=report.recalibrated.mean_contributor_rank,
        ),
        precision_delta=report.precision_delta,
        mrr_delta=report.mrr_delta,
        runs_improved=report.runs_improved,
        runs_regressed=report.runs_regressed,
        runs_unchanged=report.runs_unchanged,
        notes=report.notes,
    )


@router.post("/recalibration/train", response_model=TrainingRunOut)
async def train_recalibration(
    _admin: User = RequireAdmin,
    db: AsyncSession = Depends(get_db),
) -> TrainingRunOut:
    """Run one training round now, instead of waiting for the periodic loop.

    Synchronous on purpose: an operator triggering training wants the outcome,
    including the reason when the learner declines to train.
    """
    result = await RecalibrationLearner(db).train()
    await db.commit()
    return TrainingRunOut(
        trained=result.trained,
        reason=result.reason,
        samples=result.samples,
        positives=result.positives,
        log_loss=result.log_loss,
        version=result.weights.version if result.weights else None,
        promoted=result.promoted,
        holdout_loss=result.holdout_loss,
        incumbent_loss=result.incumbent_loss,
    )


async def _load_owned_run(
    db: AsyncSession, message_id: uuid.UUID, user_id: uuid.UUID
) -> AttributionRun:
    """Most recent run for a turn the caller owns, or 404.

    Foreign runs read as absent rather than forbidden, so turn ids stay
    non-enumerable. Shared by every route here so that rule has one home.
    """
    run = (
        await db.execute(
            select(AttributionRun)
            .where(
                AttributionRun.message_id == message_id,
                AttributionRun.user_id == user_id,
            )
            .order_by(AttributionRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if run is None:
        raise NotFoundError("Attribution not found", message_id=str(message_id))
    return run


@router.post("/{message_id}/replay", response_model=ReplayOut)
async def replay_attribution(
    message_id: uuid.UUID,
    top_k: int = DEFAULT_TOP_K,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> ReplayOut:
    """Re-rank a stored turn's evidence under the weights learned since.

    Answers "would this answer have seen the same sources today?" without
    re-running retrieval or the model — it re-scores what was already measured,
    so it is deterministic and costs nothing but two indexed reads.

    Deliberately ignores ``recalibration_enabled``: an operator needs to see
    what the learned weights *would* do before deciding to switch them on.
    """
    run = await _load_owned_run(db, message_id, current_user.id)

    retrievals = (
        (
            await db.execute(
                select(AttributionRetrieval).where(AttributionRetrieval.run_id == run.id)
            )
        )
        .scalars()
        .all()
    )
    contributing = set(
        (
            await db.execute(
                select(AttributionEdge.retrieval_id)
                .join(AttributionClaim, AttributionClaim.id == AttributionEdge.claim_id)
                .where(AttributionClaim.run_id == run.id, AttributionEdge.causal_score > 0)
                .distinct()
            )
        )
        .scalars()
        .all()
    )

    settings = get_settings()
    weights = await load_active_weights(db)
    priors = await load_document_priors(db) if weights is not None else {}

    result = replay_retrievals(
        list(retrievals),
        contributing,
        weights=weights,
        priors=priors,
        blend_weight=settings.recalibration_blend_weight,
        top_k=max(1, top_k),
    )

    return ReplayOut(
        message_id=message_id,
        run_id=run.id,
        weights_version=result.weights_version,
        applied=result.applied,
        changed=result.changed,
        top_k=result.top_k,
        entries=[
            ReplayEntryOut(
                retrieval_id=entry.retrieval_id,
                document_id=entry.document_id,
                filename=entry.filename,
                excerpt=entry.excerpt,
                contributed=entry.contributed,
                original_rank=entry.original_rank,
                replayed_rank=entry.replayed_rank,
                rank_delta=entry.rank_delta,
                original_score=entry.original_score,
                replayed_score=entry.replayed_score,
            )
            for entry in result.entries
        ],
        contributors_total=result.contributors_total,
        contributors_in_top_k_before=result.contributors_in_top_k_before,
        contributors_in_top_k_after=result.contributors_in_top_k_after,
        improvement=result.improvement,
    )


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
                    excerpt=retrieval.content[:400],
                    rank=edge.rank,
                    causal_score=edge.causal_score,
                    necessity=edge.necessity,
                    sufficiency=edge.sufficiency,
                )
            )
        claim_payloads.append(
            AttributionClaimOut(
                claim_index=claim.claim_index,
                text=claim.text,
                char_start=claim.char_start,
                char_end=claim.char_end,
                support_score=claim.support_score,
                supported=claim.supported,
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
    )
