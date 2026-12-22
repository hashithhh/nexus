"""Owner scoping and metadata filters behave the same on every search backend.

The SQLite suite exercises the Python search path. The pgvector path is raw
SQL that only PostgreSQL runs, and it once matched metadata differently
(containment against the document *or* the chunk, instead of equality per key
on the two merged). These tests run against both: always on SQLite, and on
PostgreSQL when NEXUS_TEST_POSTGRES_URL points at a migrated database, as
scripts/check_attribution.sh does in CI.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.exceptions import NotFoundError
from app.models.rag import Chunk
from app.models.user import User
from app.rag.retrieval.service import RetrievalService

POSTGRES_URL = os.environ.get("NEXUS_TEST_POSTGRES_URL")

TEXT = "Solar panel efficiency in the south field trial reached 24 percent."


@pytest_asyncio.fixture(
    params=[
        "sqlite",
        pytest.param(
            "postgres",
            marks=[
                pytest.mark.postgres,
                pytest.mark.skipif(not POSTGRES_URL, reason="set NEXUS_TEST_POSTGRES_URL"),
            ],
        ),
    ]
)
async def session(request, db_session: AsyncSession) -> AsyncIterator[AsyncSession]:
    if request.param == "sqlite":
        yield db_session
        return
    engine = create_async_engine(str(POSTGRES_URL))
    async with engine.connect() as conn:
        transaction = await conn.begin()
        factory = async_sessionmaker(bind=conn, expire_on_commit=False)
        async with factory() as pg_session:
            yield pg_session
        await transaction.rollback()
    await engine.dispose()


async def _user(session: AsyncSession) -> uuid.UUID:
    user = User(email=f"{uuid.uuid4().hex}@example.com", hashed_password="x")
    session.add(user)
    await session.flush()
    return user.id


async def _ingest(
    service: RetrievalService,
    owner: uuid.UUID,
    doc_metadata: dict,
    chunk_metadata: dict | None = None,
) -> uuid.UUID:
    document = await service.ingest_document(
        filename=f"{uuid.uuid4().hex}.txt",
        content=TEXT.encode(),
        content_type="text/plain",
        owner_id=owner,
        metadata=doc_metadata,
    )
    chunk = (
        await service.db.execute(select(Chunk).where(Chunk.document_id == document.id))
    ).scalar_one()
    if chunk_metadata is not None:
        chunk.chunk_metadata = {**(chunk.chunk_metadata or {}), **chunk_metadata}
        await service.db.flush()
    return document.id


async def _search(service: RetrievalService, owner: uuid.UUID, metadata_filter: dict) -> set:
    results = await service.search_documents(
        query="solar panel efficiency", limit=10, owner_id=owner, metadata_filter=metadata_filter
    )
    return {r.document_id for r in results}


@pytest.mark.asyncio
async def test_a_filter_may_combine_document_and_chunk_keys(session: AsyncSession) -> None:
    service = RetrievalService(session)
    owner = await _user(session)
    both = await _ingest(service, owner, {"project": "zephyr"}, {"section": "results"})
    await _ingest(service, owner, {"project": "zephyr"}, {"section": "methods"})

    found = await _search(service, owner, {"project": "zephyr", "section": "results"})

    assert found == {both}


@pytest.mark.asyncio
async def test_chunk_metadata_overrides_document_metadata(session: AsyncSession) -> None:
    service = RetrievalService(session)
    owner = await _user(session)
    overridden = await _ingest(service, owner, {"status": "draft"}, {"status": "final"})

    assert await _search(service, owner, {"status": "final"}) == {overridden}
    assert await _search(service, owner, {"status": "draft"}) == set()


@pytest.mark.asyncio
async def test_filter_values_compare_by_equality_not_containment(session: AsyncSession) -> None:
    service = RetrievalService(session)
    owner = await _user(session)
    await _ingest(service, owner, {"tags": ["solar", "field"]})

    assert await _search(service, owner, {"tags": ["solar"]}) == set()
    assert len(await _search(service, owner, {"tags": ["solar", "field"]})) == 1


@pytest.mark.asyncio
async def test_a_null_filter_value_matches_a_missing_key(session: AsyncSession) -> None:
    service = RetrievalService(session)
    owner = await _user(session)
    plain = await _ingest(service, owner, {"project": "zephyr"})

    assert await _search(service, owner, {"reviewer": None}) == {plain}


@pytest.mark.asyncio
async def test_similar_chunks_stay_inside_the_owners_documents(session: AsyncSession) -> None:
    service = RetrievalService(session)
    mine, theirs = await _user(session), await _user(session)
    await _ingest(service, mine, {"n": 1})
    await _ingest(service, mine, {"n": 2})
    foreign = await _ingest(service, theirs, {"n": 3})
    start = (
        (
            await session.execute(
                select(Chunk.id).join(Chunk.document).where(Chunk.document.has(owner_id=mine))
            )
        )
        .scalars()
        .first()
    )
    assert start is not None

    similar = await service.get_similar_chunks(chunk_id=start, owner_id=mine, limit=10)

    assert similar and foreign not in {r.document_id for r in similar}
    assert start not in {r.chunk_id for r in similar}


@pytest.mark.asyncio
async def test_another_owners_chunk_reads_as_missing(session: AsyncSession) -> None:
    service = RetrievalService(session)
    mine, theirs = await _user(session), await _user(session)
    foreign = await _ingest(service, theirs, {})
    chunk_id = (
        await session.execute(select(Chunk.id).where(Chunk.document_id == foreign))
    ).scalar_one()

    with pytest.raises(NotFoundError):
        await service.get_similar_chunks(chunk_id=chunk_id, owner_id=mine)
