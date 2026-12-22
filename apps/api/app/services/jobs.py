"""Leased jobs. No session remains checked out across model calls.

A worker may execute a job more than once. It can publish results only while
its lease token still owns the row. Output and completion share one commit.
The lease is short, so a dead worker's job is picked up quickly, and a live
worker renews it. ``job_timeout_seconds`` bounds the whole attempt.
"""

from __future__ import annotations

import asyncio
import random
import uuid
from dataclasses import dataclass
from datetime import timedelta

from opentelemetry import trace
from sqlalchemy import Select, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.attribution.engine import CausalAttributionEngine
from app.core.config import get_settings
from app.core.exceptions import AppError, NotFoundError
from app.core.logging import get_logger
from app.core.observability import JOB_EVENTS, JOB_SECONDS
from app.db.session import get_session_factory
from app.models.attribution import AttributionRetrieval, AttributionRun
from app.models.job import Job
from app.models.user import User
from app.rag.ingestion.extractors import ExtractedDocument
from app.rag.retrieval.service import RetrievalService

log = get_logger(__name__)
tracer = trace.get_tracer(__name__)
ACTIVE = ("queued", "running")
_workers: list[asyncio.Task[None]] = []


class QueueFull(AppError):
    status_code = 429
    code = "job_queue_full"


def owner_admission_lock(owner: uuid.UUID) -> Select[tuple[uuid.UUID]]:
    """Lock the owner's row against concurrent admissions, and nothing else.

    FOR NO KEY UPDATE, not FOR UPDATE: every worker insert that references the
    owner (documents, chunks, jobs) takes FOR KEY SHARE on this row until it
    commits, and FOR UPDATE waits for all of those. Under steady ingestion one
    worker always held it, admissions queued indefinitely and the API's pool
    filled with waiters until readiness failed. NO KEY UPDATE conflicts with
    itself, so admissions still serialize, but not with those inserts.
    """
    return select(User.id).where(User.id == owner).with_for_update(key_share=True)


async def admit(
    db: AsyncSession, owner: uuid.UUID, kind: str, key: uuid.UUID, *, check_capacity: bool = False
) -> Job | None:
    """Serialize admissions per account. A duplicate is free even at the limit."""
    if await db.scalar(owner_admission_lock(owner)) is None:
        raise NotFoundError("Account unavailable")
    row = await db.scalar(
        select(Job).where(Job.owner_id == owner, Job.kind == kind, Job.request_key == key)
    )
    if row is not None and not check_capacity:
        return row
    count = await db.scalar(
        select(func.count()).select_from(Job).where(Job.owner_id == owner, Job.state.in_(ACTIVE))
    )
    if (count or 0) >= get_settings().job_owner_limit:
        raise QueueFull("Too many queued jobs. Please retry later.")
    return None


@dataclass(frozen=True)
class Claim:
    job_id: uuid.UUID
    lease: uuid.UUID
    kind: str
    attempts: int


async def claim_next(db: AsyncSession) -> Claim | None:
    """One short transaction. Expired leases and queued work share the ready index."""
    settings = get_settings()
    now = await db.scalar(select(func.now()))
    assert now is not None
    job = await db.scalar(
        select(Job)
        .where(Job.state.in_(ACTIVE), Job.available_at <= now)
        .order_by(Job.available_at, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        await db.rollback()
        return None
    if job.attempts >= settings.job_max_attempts:
        await stop_job(db, job, "dead", "lease_expired")
        await db.commit()
        return None
    event = "reclaimed" if job.state == "running" else "claimed"
    job.attempts += 1
    job.lease = uuid.uuid4()
    job.state = "running"
    job.available_at = now + timedelta(seconds=settings.job_lease_seconds)
    claim = Claim(job.id, job.lease, job.kind, job.attempts)
    await db.commit()
    JOB_EVENTS.labels(claim.kind, event).inc()
    return claim


async def owned_lease(db: AsyncSession, claim: Claim) -> Job | None:
    locked: Job | None = await db.scalar(
        select(Job)
        .where(
            Job.id == claim.job_id,
            Job.lease == claim.lease,
            Job.state == "running",
            Job.available_at > func.clock_timestamp(),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return locked


async def stop_job(db: AsyncSession, job: Job, state: str, error: str | None = None) -> None:
    job.state = state
    job.lease = None
    job.error_code = error
    if state in ("completed", "cancelled"):
        job.payload = None
    if job.run_id and state in ("dead", "cancelled"):
        run = await db.get(AttributionRun, job.run_id)
        if run is not None:
            run.status = "failed" if state == "dead" else "cancelled"
    JOB_EVENTS.labels(job.kind, state).inc()


async def _execute(db: AsyncSession, claim: Claim) -> None:
    job = await db.get(Job, claim.job_id)
    if job is None or job.lease != claim.lease:
        return
    document_id = None
    run = None
    if job.kind == "attribution" and job.run_id is not None:
        run = await db.get(AttributionRun, job.run_id)
        if run is None:
            raise ValueError("snapshot missing")
        rows = list(
            await db.scalars(
                select(AttributionRetrieval)
                .where(AttributionRetrieval.run_id == run.id)
                .order_by(AttributionRetrieval.rank)
            )
        )
        await db.commit()
        engine = CausalAttributionEngine(db)
        scores = await engine.score(run.answer, rows)
    elif job.kind == "ingest" and job.payload is not None:
        data = job.payload
        await db.commit()
        document = await RetrievalService(db).ingest_extracted(
            filename=data["filename"],
            content_type=data["content_type"],
            owner_id=job.owner_id,
            checksum=data["checksum"],
            metadata={"size": data["size"]},
            extracted=ExtractedDocument(
                text=data["text"],
                metadata=data["metadata"],
                # Absent from jobs queued before page numbers were recorded.
                page_starts=[(page, offset) for page, offset in data.get("page_starts", [])],
            ),
        )
        document_id = document.id
    else:
        raise ValueError("invalid job payload")
    locked = await owned_lease(db, claim)
    if locked is None:
        # A cancellation, expiry or newer claimant wins over the stale output.
        await db.rollback()
        return
    if run is not None:
        await engine.persist(run, scores, rows)
    locked.document_id = document_id
    await stop_job(db, locked, "completed")
    await db.commit()


async def fail(db: AsyncSession, claim: Claim, reason: str) -> None:
    job = await owned_lease(db, claim)
    if job is None:
        return
    if job.attempts >= get_settings().job_max_attempts:
        await stop_job(db, job, "dead", reason)
    else:
        await stop_job(db, job, "queued", reason)
        delay = random.uniform(1, min(300, 2**job.attempts))
        now = await db.scalar(select(func.clock_timestamp()))
        assert now is not None
        job.available_at = now + timedelta(seconds=delay)
    await db.commit()


async def keep_lease(claim: Claim) -> None:
    """Renew the lease until cancelled, or until this worker no longer owns it."""
    lease = get_settings().job_lease_seconds
    while True:
        await asyncio.sleep(lease / 3)
        try:
            async with get_session_factory()() as db:
                renewed = await db.scalar(
                    update(Job)
                    .where(
                        Job.id == claim.job_id,
                        Job.lease == claim.lease,
                        Job.state == "running",
                        Job.available_at > func.clock_timestamp(),
                    )
                    .values(available_at=func.clock_timestamp() + timedelta(seconds=lease))
                    .returning(Job.id)
                    .execution_options(synchronize_session=False)
                )
                await db.commit()
        except Exception as exc:
            # Two more tries fit in the lease. If all fail it expires, and
            # owned_lease refuses this worker's output.
            log.warning("job_lease_renewal_failed", reason=type(exc).__name__)
            continue
        if renewed is None:
            return


async def run_one() -> bool:
    factory = get_session_factory()
    async with factory() as db:
        claim = await claim_next(db)
    if claim is None:
        return False
    renewal = asyncio.create_task(keep_lease(claim))
    try:
        with (
            tracer.start_as_current_span("jobs." + claim.kind),
            JOB_SECONDS.labels(claim.kind).time(),
        ):
            async with asyncio.timeout(get_settings().job_timeout_seconds), factory() as db:
                await _execute(db, claim)
    except Exception as exc:
        reason = type(exc).__name__[:80]
        log.warning("job_failed", job_id=str(claim.job_id), attempt=claim.attempts, reason=reason)
        async with factory() as db:
            await fail(db, claim, reason)
    finally:
        renewal.cancel()
    return True


async def worker() -> None:
    while True:
        try:
            if not await run_one():
                await asyncio.sleep(0.5)
        except Exception as exc:
            log.error("job_poll_failed", reason=type(exc).__name__)
            await asyncio.sleep(2)


def start_workers() -> None:
    settings = get_settings()
    if _workers or settings.uses_sqlite:
        return
    count = min(settings.job_workers, max(1, settings.database_pool_size // 2))
    _workers.extend(asyncio.create_task(worker()) for _ in range(count))


async def stop_workers() -> None:
    for task in _workers:
        task.cancel()
    await asyncio.gather(*_workers, return_exceptions=True)
    _workers.clear()


async def main() -> None:
    from app.db.redis import close_redis
    from app.db.session import dispose_engine

    if get_settings().uses_sqlite:
        raise RuntimeError("Standalone workers require PostgreSQL")
    try:
        await worker()
    finally:
        await close_redis()
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
