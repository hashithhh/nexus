"""RAG foundation tests: ingestion, chunking, embeddings, search, filters."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models.rag import Chunk, Embedding
from app.rag.chunking.recursive import RecursiveTextChunker
from app.rag.embeddings.service import EmbeddingService


async def _auth_headers(client) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": "rag@example.com", "password": "SuperSecret-123"},
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.mark.asyncio
async def test_recursive_chunking_keeps_overlap_and_metadata():
    chunker = RecursiveTextChunker(chunk_size=120, chunk_overlap=20)
    text = ("alpha beta gamma. " * 20) + "\n\n" + ("delta epsilon zeta. " * 20)

    chunks = chunker.chunk(text, {"source": "unit"})

    assert len(chunks) > 1
    assert chunks[0].metadata["source"] == "unit"
    assert chunks[0].metadata["chunk_index"] == 0
    assert all(len(chunk.text) <= 120 for chunk in chunks)


@pytest.mark.asyncio
async def test_embedding_service_generates_cached_query_vectors():
    service = EmbeddingService(cache_size=8)

    first = await service.embed_query("neural retrieval search")
    second = await service.embed_query("neural retrieval search")

    assert first == second
    assert len(first) == service.dimension
    assert any(value != 0 for value in first)


@pytest.mark.asyncio
async def test_document_upload_stores_chunks_and_embeddings(client, db_session):
    headers = await _auth_headers(client)
    content = (
        b"PostgreSQL pgvector stores embeddings for semantic search.\n\n"
        b"FastAPI exposes document ingestion and retrieval endpoints."
    )

    response = await client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("rag-notes.txt", content, "text/plain")},
        data={"metadata": '{"project":"nexus","kind":"notes"}'},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["document"]["filename"] == "rag-notes.txt"
    assert body["document"]["doc_metadata"]["project"] == "nexus"
    assert body["chunk_count"] >= 1

    chunks = (await db_session.execute(select(Chunk))).scalars().all()
    embeddings = (await db_session.execute(select(Embedding))).scalars().all()
    assert len(chunks) == body["chunk_count"]
    assert len(embeddings) == body["chunk_count"]
    assert len(embeddings[0].embedding) == body["embedding_dimension"]


@pytest.mark.asyncio
async def test_pdf_upload_extracts_text_and_creates_embeddings(client):
    headers = await _auth_headers(client)
    pdf_content = b"""%PDF-1.4
1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj
2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj
3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj
4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj
5 0 obj << /Length 72 >> stream
BT /F1 12 Tf 72 720 Td (Nexus PDF pgvector retrieval content) Tj ET
endstream endobj
xref
0 6
0000000000 65535 f 
0000000009 00000 n 
0000000058 00000 n 
0000000115 00000 n 
0000000241 00000 n 
0000000311 00000 n 
trailer << /Root 1 0 R /Size 6 >>
startxref
433
%%EOF
"""

    response = await client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("source.pdf", pdf_content, "application/pdf")},
        data={"metadata": '{"project":"nexus","format":"pdf"}'},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["chunk_count"] == 1
    assert "Nexus PDF" in body["document"]["chunks"][0]["text"]
    assert body["document"]["doc_metadata"]["page_count"] == 1


@pytest.mark.asyncio
async def test_similarity_search_and_metadata_filtering(client):
    headers = await _auth_headers(client)
    await client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={
            "file": (
                "vector-guide.md",
                b"# Vector Search\n\npgvector cosine similarity retrieves relevant chunks.",
                "text/markdown",
            )
        },
        data={"metadata": '{"project":"nexus","topic":"vectors"}'},
    )
    await client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={
            "file": (
                "cooking.txt",
                b"Sourdough bread uses flour water salt and fermentation.",
                "text/plain",
            )
        },
        data={"metadata": '{"project":"kitchen","topic":"bread"}'},
    )

    response = await client.post(
        "/api/v1/documents/search",
        headers=headers,
        json={"query": "pgvector similarity search", "limit": 3},
    )
    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert results
    assert results[0]["filename"] == "vector-guide.md"

    filtered = await client.post(
        "/api/v1/documents/search",
        headers=headers,
        json={
            "query": "pgvector similarity search",
            "limit": 3,
            "metadata_filter": {"project": "kitchen"},
        },
    )
    assert filtered.status_code == 200, filtered.text
    filtered_results = filtered.json()["results"]
    assert filtered_results
    assert all(result["metadata"]["project"] == "kitchen" for result in filtered_results)


@pytest.mark.asyncio
async def test_get_and_delete_document(client):
    headers = await _auth_headers(client)
    upload = await client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("delete-me.txt", b"temporary searchable content", "text/plain")},
    )
    document_id = upload.json()["document"]["id"]

    fetched = await client.get(f"/api/v1/documents/{document_id}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == document_id

    deleted = await client.delete(f"/api/v1/documents/{document_id}", headers=headers)
    assert deleted.status_code == 200

    missing = await client.get(f"/api/v1/documents/{document_id}", headers=headers)
    assert missing.status_code == 404


@pytest.mark.parametrize("name,content", [("broken.pdf", b"not a PDF"), ("blank.md", b"   \n")])
async def test_unreadable_document_returns_validation_error(client, name, content):
    headers = await _auth_headers(client)
    response = await client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": (name, content, "application/octet-stream")},
    )
    assert response.status_code == 422
    assert (await client.get("/api/v1/documents", headers=headers)).json()["total"] == 0


async def test_document_detail_and_removal_require_ownership(client):
    owner = await _auth_headers(client)
    upload = await client.post(
        "/api/v1/documents/upload",
        headers=owner,
        files={"file": ("private.md", b"Owner notes", "text/markdown")},
    )
    path = "/api/v1/documents/" + upload.json()["document"]["id"]
    other = await client.post(
        "/api/v1/auth/register", json={"email": "reader@example.com", "password": "SuperSecret-123"}
    )
    reader = {"Authorization": "Bearer " + other.json()["access_token"]}
    assert (await client.get(path, headers=reader)).status_code == 404
    assert (await client.delete(path, headers=reader)).status_code == 404
    assert (await client.get(path, headers=owner)).status_code == 200
