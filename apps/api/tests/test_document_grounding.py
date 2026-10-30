"""Uploaded document content must reach the answer, with a source attached.

Regression tests for a reported failure: files uploaded to the Knowledge Base
were stored, chunked, and embedded correctly, but their content never appeared
in chat answers. Measured against the live corpus, a question whose answer sat
verbatim in a chunk ("What programming languages does the resume list?" against
a chunk reading "Languages: Python, Kotlin, TypeScript, C++") retrieved nothing
and the model was instructed to reply "I cannot find that information in the
uploaded sources."

Four defects combined, each with a test here:

1. The Postgres full-text arm compiled the query with ``plainto_tsquery``,
   which ANDs every term — a chunk had to contain all of {program, languag,
   resum, list} to match at all. Covered here by the token-set tests that arm
   is now built from; the SQL itself needs Postgres and is exercised by the
   integration run rather than this suite.
2. Keyword overlap divided by a token set including the words naming the
   corpus ("resume") and the request ("list"), pushing genuine matches under
   the relevance floor.
3. The document context block sliced every chunk to 200 characters, cutting
   the answer — and cutting mid-word.
4. The citation rule was attached to the "documents" route only, so questions
   that routed to "both" got document text with nothing telling the model to
   attribute it.
"""

from __future__ import annotations

import uuid

import pytest

from app.memory.retrieval_fusion import (
    CrossSourceContextFusion,
    DocumentChunkRetriever,
    UnifiedSearchResult,
    _content_tokens,
    _keyword_overlap,
    _topic_tokens,
    build_grounded_prompt,
    route_query_sources,
)
from app.rag.retrieval.service import RetrievalService

# Mirrors the shape of the real corpus, including the glued "LanguagesC" that
# PDF extraction produces when a heading runs into the first value.
RESUME = (
    "Hashith Alakunta. Chilakaluripet, India. "
    "Technical Skills LanguagesC, C++, Python, JavaScript, HTML, CSS. "
    "Education: Bachelor of Technology in Computer Science, Vignan University, 2024."
)


# ------------------------------------------------------------ scoring tokens


def test_topic_tokens_drop_the_words_naming_the_corpus_and_the_request() -> None:
    """ "resume" and "list" cannot appear in the passage that answers this."""
    tokens = _topic_tokens("What programming languages does the resume list?")

    assert tokens == {"programming", "languages"}


def test_topic_tokens_fall_back_when_stripping_leaves_nothing() -> None:
    """ "summarize my resume" is *entirely* container and instruction.

    An empty set would silently switch the keyword signal off for it, leaving
    a whole-document request with only the vector arm to rely on.
    """
    assert _topic_tokens("summarize my resume") == {"summarize", "resume"}


def test_meta_words_no_longer_dilute_a_real_match() -> None:
    """The exact arithmetic that put the answering chunk under the floor.

    Scored over {programming, languages, list, resume} the chunk matched 1 of
    4 = 0.25, just under the 0.28 default floor.
    """
    query = "What programming languages does the resume list?"

    assert _keyword_overlap(_content_tokens(query), RESUME) < 0.28
    assert _keyword_overlap(_topic_tokens(query), RESUME) >= 0.28


def test_keyword_overlap_survives_pdf_glued_tokens() -> None:
    """ "Languages" welded to the value after it must still count as a match."""
    assert _keyword_overlap({"languages"}, "Technical Skills LanguagesC, C++") == 1.0


def test_short_query_terms_still_require_an_exact_match() -> None:
    """Prefix tolerance is for recovered word boundaries, not fuzzy matching."""
    assert _keyword_overlap({"cat"}, "the catalogue lists every category") == 0.0


# ------------------------------------------------------------------- routing


@pytest.mark.parametrize(
    "query",
    [
        "What does the handbook say about parental leave?",
        "According to the spec, what is the retry limit?",
        "Summarize the slides",
        "what are the payment terms in the contract",
        "check my notes for the deployment steps",
    ],
)
def test_realistic_phrasings_route_to_documents(query: str) -> None:
    """Users say "handbook" and "the spec", not "the uploaded document"."""
    assert route_query_sources(query) == "documents"


# ------------------------------------------------------------ context block


def test_the_document_block_is_not_truncated_mid_chunk() -> None:
    """A 200-character slice discarded ~80% of every chunk, mid-word."""
    long_chunk = UnifiedSearchResult(
        source="document",
        content="A" * 300 + " PAROLE_TOKEN " + "B" * 300,
        vector_score=0.9,
        keyword_score=0.9,
        hybrid_score=0.9,
        document_title="handbook.pdf",
    )

    context = CrossSourceContextFusion().build("q", memories=[], chunks=[long_chunk])

    assert "PAROLE_TOKEN" in context, "the answer sat past character 200 and was cut"


def test_documents_get_the_whole_budget_when_there_are_no_memories() -> None:
    """Document-scoped queries retrieve no memories, so the memory share was
    reserved out of a budget nothing could spend it on."""
    chunk = UnifiedSearchResult(
        source="document",
        content="C" * 4000,
        vector_score=0.9,
        keyword_score=0.9,
        hybrid_score=0.9,
        document_title="handbook.pdf",
    )
    fusion = CrossSourceContextFusion(token_budget=600)

    context = fusion.build("q", memories=[], chunks=[chunk])

    # 600 tokens * 4 chars, versus the 40% document share it used to get.
    assert len(context) > 600 * 4 * 0.5


# -------------------------------------------------------------------- prompt


def test_a_both_route_answer_over_documents_still_demands_a_citation() -> None:
    """The "no sources attached" report.

    Routing is keyword-based, so real document questions land on "both". They
    received document text and no instruction to attribute it.
    """
    context = (
        f"{CrossSourceContextFusion._HEADER_DOCUMENTS}\nFrom handbook.pdf:\n  - Leave is 20 days."
    )

    prompt = build_grounded_prompt("how much leave do i get", context, route="both")

    assert "Source: <filename>" in prompt


def test_a_both_route_answer_without_documents_demands_no_citation() -> None:
    """The inverse must hold, or every memory answer grows a fake source line."""
    context = "### User Memory (long-term knowledge about this user)\n- User likes Python"

    prompt = build_grounded_prompt("what do i like", context, route="both")

    assert "Source: <filename>" not in prompt


# ----------------------------------------------------- retrieval, end to end


@pytest.mark.asyncio
async def test_a_question_answerable_from_the_file_retrieves_that_file(db_session) -> None:
    """The reported bug, from ingest to retrieved chunk.

    Runs on the hash embedder (as the offline test env does), so it proves the
    lexical path alone now carries a question whose wording overlaps the
    document — which is exactly what was broken.
    """
    owner = uuid.uuid4()
    await RetrievalService(db_session).ingest_document(
        filename="resume.txt",
        content=RESUME.encode("utf-8"),
        content_type="text/plain",
        owner_id=owner,
    )

    results = await DocumentChunkRetriever(db_session).search(
        query="What programming languages does the resume list?", owner_id=owner, top_k=5
    )

    assert results, "the chunk naming the languages must be retrieved"
    assert "Python" in results[0].content


@pytest.mark.asyncio
async def test_the_same_file_uploaded_twice_yields_one_piece_of_evidence(db_session) -> None:
    """Duplicates crowded out distinct content in top_k and in the budget."""
    owner = uuid.uuid4()
    service = RetrievalService(db_session)
    for _ in range(2):
        await service.ingest_document(
            filename="resume.txt",
            content=RESUME.encode("utf-8"),
            content_type="text/plain",
            owner_id=owner,
        )

    results = await DocumentChunkRetriever(db_session).search(
        query="What programming languages does the resume list?", owner_id=owner, top_k=5
    )

    contents = [r.content for r in results]
    assert len(contents) == len(set(contents))


@pytest.mark.asyncio
async def test_search_documents_does_not_cross_user_boundaries(db_session) -> None:
    """The endpoint authenticated the caller, then searched everyone's files."""
    mine, theirs = uuid.uuid4(), uuid.uuid4()
    service = RetrievalService(db_session)
    await service.ingest_document(
        filename="mine.txt",
        content=b"My own notes about the Zephyr solar panel efficiency.",
        content_type="text/plain",
        owner_id=mine,
    )
    await service.ingest_document(
        filename="theirs.txt",
        content=b"Somebody else's notes about the Zephyr solar panel efficiency.",
        content_type="text/plain",
        owner_id=theirs,
    )

    results = await service.search_documents(
        query="Zephyr solar panel efficiency", limit=10, owner_id=mine
    )

    assert results, "sanity: the caller's own document should match"
    assert {r.filename for r in results} == {"mine.txt"}
