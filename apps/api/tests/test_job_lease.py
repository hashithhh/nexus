"""A slow job keeps its lease. Needs PostgreSQL: SQLite has no clock_timestamp."""

import asyncio
import uuid

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.models.job import Job
from app.models.user import User
from app.services import jobs
from tests.test_retrieval_scope_and_filters import POSTGRES_URL

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(not POSTGRES_URL, reason="set NEXUS_TEST_POSTGRES_URL"),
]


@pytest.fixture
async def queued(monkeypatch):
    engine = create_async_engine(POSTGRES_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(jobs, "get_session_factory", lambda: factory)
    monkeypatch.setattr(get_settings(), "job_lease_seconds", 1)
    async with factory() as db:
        user = User(email=f"{uuid.uuid4().hex}@example.com", hashed_password="x", full_name="Lease")
        db.add(user)
        await db.flush()
        job = Job(
            owner_id=user.id, kind="ingest", request_key=uuid.uuid4(), state="queued", payload={}
        )
        db.add(job)
        await db.commit()
    yield factory, job.id
    async with factory() as db:
        await db.delete(await db.get(Job, job.id))
        await db.delete(await db.get(User, user.id))
        await db.commit()
    await engine.dispose()


async def test_a_job_longer_than_its_lease_runs_once(queued, monkeypatch) -> None:
    factory, job_id = queued
    runs = []

    async def slow(db, claim):
        runs.append(claim.attempts)
        await asyncio.sleep(2.5)
        async with factory() as other:
            assert await jobs.claim_next(other) is None  # Nobody else may take it.
        locked = await jobs.owned_lease(db, claim)
        assert locked is not None
        await jobs.stop_job(db, locked, "completed")
        await db.commit()

    monkeypatch.setattr(jobs, "_execute", slow)
    assert await jobs.run_one()
    async with factory() as db:
        assert (await db.get(Job, job_id)).state == "completed"
    assert runs == [1]


async def test_a_worker_that_stops_renewing_loses_its_job(queued) -> None:
    factory, job_id = queued
    async with factory() as db:
        first = await jobs.claim_next(db)
    await asyncio.sleep(1.2)
    async with factory() as db:
        second = await jobs.claim_next(db)
        assert second is not None
        assert (second.job_id, second.attempts) == (job_id, 2)
        assert await jobs.owned_lease(db, first) is None
