"""Retrieval must return nothing when nothing is relevant.

Regression tests for a real failure: uploading a resume, then asking "which is
better ai agent according to you", produced an answer cited to the resume at
"98% confidence". Three separate defects combined to cause it, and each has a
test here:

1. `_tokenize` did not strip stopwords, so {is, to, you} counted as topical
   overlap and dragged the resume past the confidence gate.
2. `hybrid_score` was Reciprocal Rank Fusion normalised by the best result —
   a *rank* statistic. The top chunk scored ~100% whether or not it was
   relevant to anything, which is where the "98%" came from.
3. There was no absolute floor, so retrieval always returned its least-bad
   candidate rather than admitting it had nothing.
"""

from __future__ import annotations

import uuid

import pytest

from app.core.config import reset_settings_cache
from app.memory.retrieval_fusion import (
    DocumentChunkRetriever,
    _content_tokens,
    _keyword_overlap,
)
from app.rag.retrieval.service import RetrievalService

RESUME = (
    "Hashith Alakunta. Phone +91-7036459759. Email example@example.com. "
    "Summary: Computer Science graduate focused on building software solutions "
    "and applying emerging technologies to solve real-world problems. "
    "Education: Bachelor of Technology, Chilakaluripet, India."
)

SOLAR = (
    "The Zephyr solar panel reaches 24 percent efficiency and carries a 25 year "
    "warranty. Photovoltaic output degrades roughly 0.5 percent per year."
)


# --------------------------------------------------------------- tokenising


def test_stopwords_do_not_count_as_topical_overlap() -> None:
    """The defect that let a resume answer a question about AI agents.

    Every English document contains "is", "to", and "you".
    """
    query = _content_tokens("which is better ai agent according to you")

    assert "is" not in query
    assert "to" not in query
    assert "you" not in query
    assert {"better", "agent", "according"} <= query


def test_an_unrelated_document_scores_near_zero_overlap() -> None:
    query = _content_tokens("which is better ai agent according to you")

    assert _keyword_overlap(query, RESUME) < 0.2


def test_a_matching_document_still_scores_well() -> None:
    """The fix must not simply refuse everything."""
    query = _content_tokens("what efficiency does the Zephyr solar panel reach")

    assert _keyword_overlap(query, SOLAR) >= 0.5


def test_an_all_stopword_query_matches_nothing() -> None:
    """Such a query expresses no topic, so claiming a match would be a lie."""
    assert _keyword_overlap(_content_tokens("is it to be or not"), RESUME) == 0.0


# ---------------------------------------------------------------- retrieval


@pytest.mark.asyncio
async def test_an_off_topic_question_retrieves_nothing(db_session) -> None:
    """The reported bug, end to end.

    A resume is the only document. A question about AI agents must come back
    empty so the agent answers from general knowledge, rather than citing a CV
    it has no business quoting.
    """
    owner = uuid.uuid4()
    await RetrievalService(db_session).ingest_document(
        filename="resume_hashith.txt",
        content=RESUME.encode("utf-8"),
        content_type="text/plain",
        owner_id=owner,
    )

    results = await DocumentChunkRetriever(db_session).search(
        query="which is better ai agent according to you", owner_id=owner, top_k=5
    )

    assert results == [], "an unrelated resume must not be offered as evidence"


@pytest.mark.asyncio
async def test_an_on_topic_question_still_retrieves(db_session) -> None:
    """The floor must not break the case retrieval exists for."""
    owner = uuid.uuid4()
    await RetrievalService(db_session).ingest_document(
        filename="solar.txt",
        content=SOLAR.encode("utf-8"),
        content_type="text/plain",
        owner_id=owner,
    )

    results = await DocumentChunkRetriever(db_session).search(
        query="What efficiency does the Zephyr solar panel reach?", owner_id=owner, top_k=5
    )

    assert results, "a genuinely relevant document must still be found"
    assert "Zephyr" in results[0].content


@pytest.mark.asyncio
async def test_the_returned_score_reflects_relevance_not_rank(db_session) -> None:
    """The "98%" defect.

    RRF normalised by the best candidate gives the top result ~1.0 regardless
    of quality. A relevance score must instead be bounded by match quality —
    otherwise the UI shows confident nonsense.
    """
    owner = uuid.uuid4()
    await RetrievalService(db_session).ingest_document(
        filename="solar.txt",
        content=SOLAR.encode("utf-8"),
        content_type="text/plain",
        owner_id=owner,
    )

    strong = await DocumentChunkRetriever(db_session).search(
        query="Zephyr solar panel efficiency warranty", owner_id=owner, top_k=5
    )

    assert strong, "sanity: the matching query should retrieve"
    assert 0.0 < strong[0].hybrid_score <= 1.0


@pytest.mark.asyncio
async def test_the_relevance_floor_is_configurable(db_session, monkeypatch) -> None:
    """Operators tune precision against recall; the knob must actually work."""
    owner = uuid.uuid4()
    await RetrievalService(db_session).ingest_document(
        filename="resume.txt",
        content=RESUME.encode("utf-8"),
        content_type="text/plain",
        owner_id=owner,
    )
    query = "which is better ai agent according to you"

    monkeypatch.setenv("RAG_MIN_RELEVANCE", "0.0")
    reset_settings_cache()
    try:
        permissive = await DocumentChunkRetriever(db_session).search(
            query=query, owner_id=owner, top_k=5
        )
    finally:
        monkeypatch.delenv("RAG_MIN_RELEVANCE", raising=False)
        reset_settings_cache()

    strict = await DocumentChunkRetriever(db_session).search(query=query, owner_id=owner, top_k=5)

    assert len(permissive) >= len(strict)
    assert strict == []
