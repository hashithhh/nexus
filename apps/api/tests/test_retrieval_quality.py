"""Regression tests for source routing, hybrid retrieval, grounding, chunking.

Covers the production-audit fixes:
- query → source routing (documents-only vs memories-only vs both)
- Reciprocal Rank Fusion math
- lexical reranker ordering
- grounded prompt building (refusal line, hygiene rules, no label leaks)
- structure-aware chunking (sections, overlap, bullet integrity)
- memories list accepts the frontend's limit=200
"""

from __future__ import annotations

import uuid
from itertools import pairwise

import pytest

from app.memory.retrieval_fusion import (
    _rrf_merge,
    build_grounded_prompt,
    route_query_sources,
)
from app.rag.chunking.recursive import RecursiveTextChunker
from app.rag.retrieval.reranker import LexicalReranker

# ---------------------------------------------------------------- routing


@pytest.mark.parametrize(
    "query",
    [
        "What skills are in the uploaded resume?",
        "Summarize the PDF I gave you",
        "What does the document say about pricing?",
        "List the projects from my CV",
        "search the knowledge base for the deployment steps",
    ],
)
def test_document_queries_route_to_documents_only(query: str) -> None:
    assert route_query_sources(query) == "documents"


@pytest.mark.parametrize(
    "query",
    [
        "Do you remember my name?",
        "What are my preferences?",
        "What's my favorite color?",
        "Tell me what you know about me",
    ],
)
def test_memory_queries_route_to_memories_only(query: str) -> None:
    assert route_query_sources(query) == "memories"


def test_neutral_query_routes_to_both() -> None:
    assert route_query_sources("Explain retrieval-augmented generation") == "both"


def test_explicit_cross_source_query_routes_to_both() -> None:
    assert route_query_sources("Compare my preferences with what the document recommends") == "both"


# ---------------------------------------------------------------- RRF


def test_rrf_rewards_agreement_between_rankings() -> None:
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    fused = _rrf_merge(vector_ranking=[a, b, c], keyword_ranking=[b, a])
    # b: 1/(60+2) + 1/(60+1); a: 1/(60+1) + 1/(60+2) — tied; c only in one list.
    assert fused[a] == pytest.approx(fused[b])
    assert fused[a] > fused[c]


def test_rrf_single_list_preserves_order() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    fused = _rrf_merge(vector_ranking=[a, b], keyword_ranking=[])
    assert fused[a] > fused[b]


# ---------------------------------------------------------------- reranker


def test_lexical_reranker_prefers_exact_phrase() -> None:
    reranker = LexicalReranker()
    scores = reranker.score(
        "python developer experience",
        [
            "Five years of python developer experience at Acme.",
            "Java engineer; some scripting exposure.",
        ],
    )
    assert scores[0] > scores[1]


# ---------------------------------------------------------------- grounding


def test_document_prompt_contains_refusal_and_citation_rules() -> None:
    prompt = build_grounded_prompt("What skills?", "### Document Context\n- Python", "documents")
    assert "I cannot find that information in the uploaded sources." in prompt
    assert "Source: <filename>" in prompt
    assert "Current User Query:\nWhat skills?" in prompt


def test_document_prompt_with_empty_context_forces_refusal() -> None:
    prompt = build_grounded_prompt("What skills are in the resume?", "", "documents")
    assert "I cannot find that information in the uploaded sources." in prompt


def test_all_prompts_forbid_internal_labels() -> None:
    for route in ("documents", "memories", "both"):
        prompt = build_grounded_prompt("q", "some context", route)
        assert "Never mention or quote the context sections" in prompt
        assert "synthesizing" in prompt


def test_empty_context_non_document_answers_from_general_knowledge() -> None:
    """Previously this returned the bare query.

    That was the one path sending no rules at all — including the rule against
    inventing a "Source:" line — which is exactly where a fabricated citation
    is most likely, since the model has nothing to anchor to. It now carries
    the hygiene rules and an explicit instruction to cite nothing.
    """
    for route in ("both", "memories"):
        prompt = build_grounded_prompt("hello", "", route)
        assert "hello" in prompt
        assert "general knowledge" in prompt
        assert "do not add a Source line" in prompt


# ---------------------------------------------------------------- chunking


RESUME = (
    "JANE DOE\n"
    "Senior Engineer\n\n"
    "SKILLS\n"
    "- Python\n"
    "- JavaScript\n"
    "- React\n"
    "- Node.js\n\n"
    "EXPERIENCE\n"
    "Acme Corp (2019-2024): built distributed data pipelines. "
    + "Delivered many projects across teams. "
    * 30
)


def test_chunks_never_straddle_sections_and_carry_section_metadata() -> None:
    chunker = RecursiveTextChunker(chunk_size=400, chunk_overlap=100)
    chunks = chunker.chunk(RESUME)
    skills_chunks = [c for c in chunks if c.metadata.get("section") == "SKILLS"]
    assert skills_chunks, "SKILLS section must produce its own chunk(s)"
    # The whole skills list stays together in one chunk.
    assert all(
        skill in skills_chunks[0].text for skill in ("Python", "JavaScript", "React", "Node.js")
    )
    # No skills chunk contains experience content and vice versa.
    assert all("Acme" not in c.text for c in skills_chunks)
    experience_chunks = [c for c in chunks if c.metadata.get("section") == "EXPERIENCE"]
    assert experience_chunks
    assert all("JavaScript" not in c.text for c in experience_chunks)


def test_consecutive_chunks_overlap() -> None:
    chunker = RecursiveTextChunker(chunk_size=300, chunk_overlap=120)
    body = "word " * 400
    chunks = chunker.chunk(f"INTRO\n{body}")
    assert len(chunks) >= 2
    for prev, nxt in pairwise(chunks):
        tail = prev.text[-40:]
        assert tail.split()[0] in nxt.text[:200]


def test_markdown_headers_are_preserved_at_chunk_start() -> None:
    text = "## Overview\nIntro paragraph.\n\n## Details\n" + "Detail sentence. " * 100
    chunker = RecursiveTextChunker(chunk_size=400, chunk_overlap=80)
    chunks = chunker.chunk(text)
    sections = {c.metadata.get("section") for c in chunks}
    assert "Overview" in sections
    assert "Details" in sections


# ---------------------------------------------------------------- memories API


@pytest.mark.asyncio
async def test_memories_list_accepts_frontend_page_size(client) -> None:
    register = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "retrieval.tester@example.com",
            "password": "SuperSecret-123",
            "full_name": "Retrieval Tester",
        },
    )
    assert register.status_code == 201, register.text
    headers = {"Authorization": f"Bearer {register.json()['access_token']}"}
    response = await client.get("/api/v1/memories?limit=200", headers=headers)
    assert response.status_code == 200
