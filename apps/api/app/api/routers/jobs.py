"""Account-scoped durable work, with explicit cancellation and dead-letter replay."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, Header, UploadFile
from pydantic import ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.db.session import get_db
from app.models.attribution import AttributionRun
from app.models.job import Job, JobEvent
from app.models.user import User
from app.rag.ingestion.extractors import DocumentTextExtractor
from app.schemas.common import APIModel
from app.services.jobs import ACTIVE, admit, owner_admission_lock, stop_job

router = APIRouter(prefix="/jobs", tags=["jobs"])
MAX_UPLOAD = 16 * 1024 * 1024


class JobOut(APIModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    request_key: uuid.UUID
    kind: str
    state: str
    attempts: int
    error_code: str | None
    document_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


@router.post("/ingest", response_model=JobOut, status_code=202)
async def queue_document(
    file: Annotated[UploadFile, File()],
    idempotency_key: Annotated[uuid.UUID, Header()],
    user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> JobOut:
    """Only extracted text after configured redaction can enter a job."""
    if db.get_bind().dialect.name != "postgresql":
        raise ValidationError(
            "Queued ingestion requires PostgreSQL. Use the synchronous upload endpoint."
        )
    owner = user.id
    await db.commit()
    content = await file.read(MAX_UPLOAD + 1)
    if len(content) > MAX_UPLOAD:
        raise ValidationError("Queued uploads are limited to 16 MiB")
    filename = file.filename or "document"
    mime = file.content_type or "application/octet-stream"
    if len(filename) > 512 or len(mime) > 128:
        raise ValidationError("File name or type is too long")
    checksum = hashlib.sha256(content).hexdigest()
    extracted = await asyncio.to_thread(DocumentTextExtractor().extract, filename, content, mime)
    if not extracted.text or len(extracted.text) > 2_000_000:
        raise ValidationError("Expected 1 to 2,000,000 readable characters")
    job = await admit(db, owner, "ingest", idempotency_key)
    if job is None:
        job = Job(
            owner_id=owner,
            request_key=idempotency_key,
            kind="ingest",
            fingerprint=checksum,
            payload={
                "text": extracted.text,
                "page_starts": extracted.page_starts,
                "metadata": extracted.metadata,
                "checksum": checksum,
                "filename": filename,
                "content_type": mime,
                "size": len(content),
            },
        )
        db.add(job)
        await db.commit()
    elif job.fingerprint != checksum:
        raise ConflictError("This request key already identifies a different document")
    return JobOut.model_validate(job)


@router.get("")
async def recent(user: User = CurrentUser, db: AsyncSession = Depends(get_db)) -> list[JobOut]:
    rows = await db.scalars(
        select(Job).where(Job.owner_id == user.id).order_by(Job.created_at.desc(), Job.id).limit(50)
    )
    return [JobOut.model_validate(row) for row in rows]


async def find(db: AsyncSession, owner: uuid.UUID, key: uuid.UUID, *, lock: bool = False) -> Job:
    stmt = select(Job).where(Job.id == key, Job.owner_id == owner)
    job = await db.scalar(stmt.with_for_update() if lock else stmt)
    if job is None:
        raise NotFoundError("Job not found")
    return job


@router.get("/{job_id}")
async def status(
    job_id: uuid.UUID, user: User = CurrentUser, db: AsyncSession = Depends(get_db)
) -> JobOut:
    return JobOut.model_validate(await find(db, user.id, job_id))


@router.post("/{job_id}/cancel")
async def cancel(
    job_id: uuid.UUID, user: User = CurrentUser, db: AsyncSession = Depends(get_db)
) -> JobOut:
    job = await find(db, user.id, job_id, lock=True)
    if job.state not in (*ACTIVE, "dead"):
        raise ConflictError("Job is already closed")
    await stop_job(db, job, "cancelled")
    await db.commit()
    await db.refresh(job)
    return JobOut.model_validate(job)


@router.post("/{job_id}/retry")
async def retry(
    job_id: uuid.UUID, user: User = CurrentUser, db: AsyncSession = Depends(get_db)
) -> JobOut:
    # Account before job, the order admission uses. FOR NO KEY UPDATE, not
    # FOR UPDATE: see owner_admission_lock.
    await db.execute(owner_admission_lock(user.id))
    job = await find(db, user.id, job_id, lock=True)
    if job.state != "dead":
        raise ConflictError("Only dead-letter jobs can be retried")
    await admit(db, user.id, job.kind, job.request_key, check_capacity=True)
    job.attempts = 0
    job.state = "queued"
    job.available_at = datetime.now(UTC)
    job.error_code = None
    if job.run_id:
        run = await db.get(AttributionRun, job.run_id)
        if run:
            run.status = "pending"
    await db.commit()
    await db.refresh(job)
    return JobOut.model_validate(job)


class EventOut(APIModel):
    model_config = ConfigDict(from_attributes=True)
    event: str
    state: str
    attempt: int
    error_code: str | None
    occurred_at: datetime


class HistoryOut(APIModel):
    events: list[EventOut]
    truncated: bool


@router.get("/{job_id}/events")
async def history(
    job_id: uuid.UUID, user: User = CurrentUser, db: AsyncSession = Depends(get_db)
) -> HistoryOut:
    """Return the newest 100 transitions in execution order, without reading job content."""
    owner_job = select(Job.id).where(Job.id == job_id, Job.owner_id == user.id)
    if await db.scalar(owner_job) is None:
        raise NotFoundError("Job not found")
    rows = (
        await db.scalars(
            select(JobEvent)
            .where(JobEvent.job_id.in_(owner_job))
            .order_by(JobEvent.id.desc())
            .limit(101)
        )
    ).all()
    return HistoryOut(
        events=[EventOut.model_validate(e) for e in reversed(rows[:100])], truncated=len(rows) > 100
    )
