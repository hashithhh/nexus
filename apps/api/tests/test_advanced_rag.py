from __future__ import annotations

import uuid
from unittest.mock import AsyncMock

import pytest

from app.rag.retrieval.context import DocumentChunkRetriever, UnifiedSearchResult
from app.rag.retrieval.context_compressor import ContextCompressor
from app.rag.retrieval.query_rewriter import QueryRewriter
from app.rag.retrieval.reasoning import MultiDocumentReasoner


@pytest.mark.asyncio
async def test_query_rewriter_resolves_pronouns_rule_based():
    rewriter = QueryRewriter()
    history = [
        {"role": "user", "content": "I want to install PostgreSQL."},
        {"role": "assistant", "content": "Great, I can help you set up PostgreSQL using Docker."},
    ]
    # "it" should resolve or add context of PostgreSQL/Docker
    rewritten = await rewriter.rewrite("How do I configure it?", history)
    assert rewritten
    assert "configure it" in rewritten[0]
    assert "PostgreSQL" in rewritten[0] or "Docker" in rewritten[0]


@pytest.mark.asyncio
async def test_query_rewriter_with_llm():
    mock_llm = AsyncMock(return_value="Install PostgreSQL via Docker Compose")
    rewriter = QueryRewriter(llm_caller=mock_llm)
    history = [
        {"role": "user", "content": "I need help with PostgreSQL."},
    ]
    rewritten = await rewriter.rewrite("How to set it up?", history)
    assert rewritten == ["Install PostgreSQL via Docker Compose"]
    mock_llm.assert_called_once()


def test_context_compressor_reduces_token_usage():
    # token_budget=20 tokens => ~80 chars
    compressor = ContextCompressor(token_budget=20)
    query = "dark mode theme"
    chunks = [
        {
            "content": "This is a sentence about cooking bread. It has nothing to do with themes.",
            "source_id": uuid.uuid4(),
            "filename": "cooking.txt",
            "source": "document",
        },
        {
            "content": "We support dark mode themes. Dark mode themes reduce eye strain. Themes use color #1e1e2e.",
            "source_id": uuid.uuid4(),
            "filename": "theme-guide.md",
            "source": "document",
        },
    ]
    compressed = compressor.compress_chunks(query, chunks)
    # The irrelevant sentences should be dropped, leaving only dark mode theme sentences
    assert len(compressed) >= 1
    text = " ".join([c["content"] for c in compressed])
    assert "dark mode" in text.lower()
    assert "cooking bread" not in text.lower()
    assert len(text) <= 85  # fits budget


def test_multi_document_reasoner_detects_conflicts_and_complements():
    reasoner = MultiDocumentReasoner()

    # Contradiction: the two documents give different hex colors.
    chunks = [
        UnifiedSearchResult(
            source="document",
            content="The recommended dark mode background is #000000.",
            vector_score=0.8,
            keyword_score=0.8,
            hybrid_score=0.8,
            document_title="old-guide.md",
        ),
        UnifiedSearchResult(
            source="document",
            content="The recommended dark mode background is #1e1e2e.",
            vector_score=0.8,
            keyword_score=0.8,
            hybrid_score=0.8,
            document_title="style-guide.md",
        ),
    ]

    reasoning_text = reasoner.reason("dark mode background", chunks)
    assert "Potential Conflicts Found" in reasoning_text
    assert "#000000" in reasoning_text and "#1e1e2e" in reasoning_text
    assert "Citation Rule" in reasoning_text


@pytest.mark.asyncio
async def test_hybrid_document_search_combines_vector_and_keyword(db_session):
    from app.rag.retrieval.service import RetrievalService

    retriever = DocumentChunkRetriever(db_session, vector_weight=0.5, keyword_weight=0.5)
    service = RetrievalService(db_session)
    user_id = uuid.uuid4()

    # Ingest documents
    await service.ingest_document(
        filename="doc1.txt",
        content=b"Nexus is a next-generation multi-agent autonomous framework built in Python.",
        content_type="text/plain",
        owner_id=user_id,
    )
    await service.ingest_document(
        filename="doc2.txt",
        content=b"The weather in Paris is beautiful during the spring and summer months.",
        content_type="text/plain",
        owner_id=user_id,
    )

    # Search for Paris - Paris matches keyword Paris and Paris concept
    results = await retriever.search(query="Paris multi-agent", owner_id=user_id, top_k=2)
    assert len(results) >= 1
    # Check that keyword scores are computed
    assert results[0].keyword_score > 0 or results[1].keyword_score > 0
    assert results[0].hybrid_score > 0
