"""VECTOR_BACKEND=lodestone: the seam in front of document-chunk vector search.

Lodestone is replaced here by an in-process fake speaking its HTTP API v1
(exact inner-product search over what was PUT). The real server is exercised
by tests marked ``integration`` at the bottom, which need LODESTONE_SERVER to
point at a built ``lodestone_server`` binary.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import uuid
from collections.abc import Iterator

import httpx
import pytest
from sqlalchemy import select

from app.core.config import reset_settings_cache
from app.models.rag import Embedding
from app.rag.retrieval.context import DocumentChunkRetriever
from app.rag.retrieval.service import RetrievalService
from app.rag.vector_backend import LodestoneClient, LodestoneError, vector_key

DIM = 384

TOPICS = [
    "postgres stores rows in heap pages and uses write ahead logging for durability",
    "hnsw builds a layered proximity graph for approximate nearest neighbour search",
    "solar panels convert sunlight into electricity with photovoltaic cells",
    "the kill test crashes the process at random points and checks confirmed writes",
    "fastapi routes requests to async handlers and validates bodies with pydantic",
    "a write ahead log is fsynced before the write is acknowledged to the client",
    "photovoltaic efficiency degrades slowly over the lifetime of a solar panel",
    "graph based ann indexes trade recall for latency through the ef parameter",
]


class FakeLodestone(httpx.AsyncBaseTransport):
    """lodestone_server's v1 API over a dict, with exact search."""

    def __init__(self, fail_writes: bool = False) -> None:
        self.vectors: dict[int, list[float]] = {}
        self.search_ks: list[int] = []
        self.fail_writes = fail_writes

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if match := re.fullmatch(r"/v1/vectors/(\d+)", path):
            key = int(match.group(1))
            if self.fail_writes:
                return httpx.Response(503, json={"error": {"code": "io_error", "message": "x"}})
            if request.method == "PUT":
                vector = json.loads(request.content)["vector"]
                assert len(vector) == DIM
                self.vectors[key] = vector
                return httpx.Response(200, json={"id": key})
            if request.method == "DELETE":
                if self.vectors.pop(key, None) is None:
                    return httpx.Response(404, json={"error": {"code": "not_found"}})
                return httpx.Response(200, json={"id": key})
        if path == "/v1/search" and request.method == "POST":
            body = json.loads(request.content)
            query, k = body["vector"], body["k"]
            self.search_ks.append(k)
            scored = sorted(
                (-sum(a * b for a, b in zip(query, v, strict=True)), key)
                for key, v in self.vectors.items()
            )
            hits = [{"id": key, "distance": d} for d, key in scored[:k]]
            return httpx.Response(200, json={"hits": hits})
        return httpx.Response(404, json={"error": {"code": "not_found"}})


def _assert_same_ranking(got: list[tuple[uuid.UUID, float]], want: list[tuple[uuid.UUID, float]]):
    """Same scores in the same order, and the same ids wherever the score is
    not tied (hash embeddings give many chunks a score of exactly 0, and the
    two paths may order a tie differently)."""
    assert [round(s, 6) for _, s in got] == [round(s, 6) for _, s in want]
    tied = {round(s, 6) for _, s in want if [round(x, 6) for _, x in want].count(round(s, 6)) > 1}
    tied.add(round(want[-1][1], 6))  # a tie may continue past the cut
    for (g, gs), (w, _) in zip(got, want, strict=True):
        if round(gs, 6) not in tied:
            assert g == w


@pytest.fixture
def fake() -> FakeLodestone:
    return FakeLodestone()


@pytest.fixture
def lodestone(fake: FakeLodestone) -> LodestoneClient:
    return LodestoneClient("http://lodestone.test", transport=fake)


async def _ingest(service: RetrievalService, owner: uuid.UUID, texts: list[str], **meta) -> None:
    for i, text in enumerate(texts):
        await service.ingest_document(
            filename=f"doc-{i}.txt",
            content=text.encode(),
            content_type="text/plain",
            owner_id=owner,
            metadata=meta or None,
        )


def test_vector_key_is_63_bits_and_stable() -> None:
    chunk = uuid.uuid4()
    assert vector_key(chunk) == vector_key(chunk)
    assert 0 <= vector_key(chunk) < 2**63


@pytest.mark.asyncio
async def test_ingest_writes_every_chunk_normalised(db_session, fake, lodestone) -> None:
    owner = uuid.uuid4()
    await _ingest(RetrievalService(db_session, lodestone=lodestone), owner, TOPICS)

    rows = (await db_session.execute(select(Embedding))).scalars().all()
    assert len(rows) == len(TOPICS)
    assert {r.vector_key for r in rows} == set(fake.vectors)
    for row in rows:
        assert row.vector_key == vector_key(row.chunk_id)
        stored = fake.vectors[row.vector_key]
        assert math.isclose(math.sqrt(sum(v * v for v in stored)), 1.0, rel_tol=1e-6)


@pytest.mark.asyncio
async def test_search_matches_the_exact_python_path(db_session, lodestone) -> None:
    owner = uuid.uuid4()
    with_lodestone = RetrievalService(db_session, lodestone=lodestone)
    await _ingest(with_lodestone, owner, TOPICS)
    baseline = RetrievalService(db_session)  # SQLite: exact cosine in Python
    assert baseline.lodestone is None

    for query in ["solar panel efficiency", "write ahead log fsync", "hnsw graph recall"]:
        got = await with_lodestone.search_documents(query=query, limit=3, owner_id=owner)
        want = await baseline.search_documents(query=query, limit=3, owner_id=owner)
        _assert_same_ranking(
            [(r.chunk_id, r.score) for r in got], [(r.chunk_id, r.score) for r in want]
        )
        assert got[0].chunk_id == want[0].chunk_id


@pytest.mark.asyncio
async def test_owner_filter_grows_the_request_until_enough_survive(
    db_session, fake, lodestone, monkeypatch
) -> None:
    """Lodestone cannot filter; pgvector can. Nearer chunks owned by someone
    else must not crowd the caller's chunks out of the result."""
    monkeypatch.setenv("LODESTONE_OVERFETCH", "1")
    reset_settings_cache()
    try:
        me, other = uuid.uuid4(), uuid.uuid4()
        service = RetrievalService(db_session, lodestone=lodestone)
        await _ingest(service, other, [f"solar panel efficiency report {i}" for i in range(12)])
        await _ingest(service, me, TOPICS)

        got = await service.search_documents(query="solar panel efficiency", limit=2, owner_id=me)

        assert len(got) == 2
        assert all(r.document_id for r in got)
        assert "solar" in got[0].text
        assert fake.search_ks[0] == 2 and fake.search_ks[-1] > 2  # it asked again, for more
    finally:
        reset_settings_cache()


@pytest.mark.asyncio
async def test_metadata_filter_and_exclude(db_session, lodestone) -> None:
    owner = uuid.uuid4()
    service = RetrievalService(db_session, lodestone=lodestone)
    await _ingest(service, owner, TOPICS[:4], project="alpha")
    await _ingest(service, owner, TOPICS[4:], project="beta")

    got = await service.search_documents(
        query="solar", limit=8, owner_id=owner, metadata_filter={"project": "beta"}
    )
    assert got and all(r.metadata["project"] == "beta" for r in got)

    first = got[0].chunk_id
    similar = await service.get_similar_chunks(chunk_id=first, owner_id=owner, limit=8)
    assert first not in {r.chunk_id for r in similar}


@pytest.mark.asyncio
async def test_orphans_in_lodestone_are_ignored(db_session, fake, lodestone) -> None:
    owner = uuid.uuid4()
    service = RetrievalService(db_session, lodestone=lodestone)
    await _ingest(service, owner, TOPICS)
    query_vector = await service.embedding_service.embed_query("solar panel")
    await lodestone.upsert(12345, query_vector)  # nearest possible, but no row

    got = await service.search_documents(query="solar panel", limit=3, owner_id=owner)
    assert len(got) == 3
    assert math.isclose(max(r.score for r in got), got[0].score)
    assert all(r.score < 0.999 for r in got)


@pytest.mark.asyncio
async def test_delete_document_removes_its_vectors(db_session, fake, lodestone) -> None:
    owner = uuid.uuid4()
    service = RetrievalService(db_session, lodestone=lodestone)
    await _ingest(service, owner, TOPICS[:2])
    document = (await service.search_documents(query=TOPICS[0], limit=1, owner_id=owner))[0]
    keys_before = set(fake.vectors)

    await service.delete_document(document.document_id, owner_id=owner)

    removed = keys_before - set(fake.vectors)
    assert removed == {vector_key(document.chunk_id)}


@pytest.mark.asyncio
async def test_failed_lodestone_write_fails_the_ingest(db_session) -> None:
    broken = LodestoneClient("http://lodestone.test", transport=FakeLodestone(fail_writes=True))
    with pytest.raises(LodestoneError):
        await RetrievalService(db_session, lodestone=broken).ingest_document(
            filename="x.txt", content=b"some text", content_type="text/plain", owner_id=uuid.uuid4()
        )


@pytest.mark.asyncio
async def test_agent_retriever_vector_arm_matches_the_python_path(db_session, lodestone) -> None:
    owner = uuid.uuid4()
    await _ingest(RetrievalService(db_session, lodestone=lodestone), owner, TOPICS)
    via_lodestone = DocumentChunkRetriever(db_session, lodestone=lodestone)
    baseline = DocumentChunkRetriever(db_session)
    query_vector = await baseline.embedding_service.embed_query("write ahead log durability")

    got = await via_lodestone._search_lodestone(query_vector, owner, 4)
    want = await baseline._search_python(query_vector, owner, 4)
    _assert_same_ranking(
        [(r.source_id, r.vector_score) for r in got], [(r.source_id, r.vector_score) for r in want]
    )

    full = await via_lodestone.search("write ahead log durability", owner_id=owner, top_k=3)
    assert full and "write ahead log" in full[0].content


# ------------------------------------------------------------ real server


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def real_lodestone() -> Iterator[LodestoneClient]:
    binary = os.environ.get("LODESTONE_SERVER")
    if not binary:
        pytest.skip("set LODESTONE_SERVER to a lodestone_server binary")
    data = tempfile.mkdtemp(prefix="lodestone-")
    port = _free_port()
    proc = subprocess.Popen(
        [binary, "--dir", data, "--dim", str(DIM), "--metric", "ip", "--port", str(port)]
    )
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                if httpx.get(f"{url}/healthz", timeout=0.2).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.05)
        yield LodestoneClient(url)
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        shutil.rmtree(data, ignore_errors=True)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_against_a_real_lodestone_server(db_session, real_lodestone) -> None:
    owner = uuid.uuid4()
    service = RetrievalService(db_session, lodestone=real_lodestone)
    await _ingest(service, owner, TOPICS)
    baseline = RetrievalService(db_session)

    for query in ["solar panel efficiency", "write ahead log fsync", "hnsw graph recall"]:
        got = await service.search_documents(query=query, limit=3, owner_id=owner)
        want = await baseline.search_documents(query=query, limit=3, owner_id=owner)
        _assert_same_ranking(
            [(r.chunk_id, r.score) for r in got], [(r.chunk_id, r.score) for r in want]
        )

    document = got[0].document_id
    await service.delete_document(document, owner_id=owner)
    after = await service.search_documents(query="hnsw graph recall", limit=8, owner_id=owner)
    assert document not in {r.document_id for r in after}
    await real_lodestone.aclose()
