"""Phase 3 memory + RAG pipeline tests.

Covers every layer: extraction, ranking, fusion, evolution, the full
`process_interaction` pipeline, the `/memory/*` endpoints, and the RAG
injection path through the agents endpoint.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select

from app.agents.base_agent import BaseAgent
from app.memory.extraction import ExtractedMemoryType, MemoryExtractor
from app.memory.fusion import MemoryContextBuilder
from app.memory.persistent import MemorySearchResult
from app.memory.pipeline import MemoryPipeline
from app.memory.ranking import MemoryRanker, RankedMemory
from app.models.rag import Memory


async def _auth_headers(client, email: str = "memory@example.com") -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "SuperSecret-123"},
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _memory(
    content: str,
    *,
    memory_type: str = "fact",
    importance: float = 0.5,
    age_days: float = 0.0,
    tags: list[str] | None = None,
) -> Memory:
    timestamp = datetime.now(UTC) - timedelta(days=age_days)
    return Memory(
        id=uuid.uuid4(),
        memory_type=memory_type,
        content=content,
        memory_metadata={"importance": importance, "tags": tags or []},
        created_at=timestamp,
        updated_at=timestamp,
    )


# ------------------------------------------------------------------ extraction


def test_extractor_detects_facts_preferences_and_goals():
    extractor = MemoryExtractor(capture_interactions=False)
    memories = extractor.extract(
        "I live in Berlin and I work at Acme. I prefer dark mode over light mode. "
        "I'm building a task manager app."
    )

    contents = {m.content for m in memories}
    assert "User lives in Berlin" in contents
    assert "User works at Acme" in contents
    assert "User prefers dark mode over light mode" in contents
    assert "User is building a task manager app" in contents

    by_content = {m.content: m for m in memories}
    assert by_content["User lives in Berlin"].memory_type == ExtractedMemoryType.FACT
    assert by_content["User lives in Berlin"].slot == "location"
    assert by_content["User lives in Berlin"].exclusive is True
    assert (
        by_content["User prefers dark mode over light mode"].memory_type
        == ExtractedMemoryType.PREFERENCE
    )
    assert by_content["User is building a task manager app"].memory_type == (
        ExtractedMemoryType.SUMMARY
    )
    assert all(0.0 <= m.importance_score <= 1.0 for m in memories)
    assert all(m.occurred_at.tzinfo is not None for m in memories)


def test_extractor_filters_noise_and_deduplicates():
    extractor = MemoryExtractor(capture_interactions=False)

    assert extractor.extract("hi") == []
    assert extractor.extract("thanks") == []
    assert extractor.extract("ok") == []

    # Overlapping rules on the same clause must not create near-duplicates.
    memories = extractor.extract("I use PostgreSQL for storing embeddings.")
    assert len(memories) == 1
    assert memories[0].content == "User uses PostgreSQL for storing embeddings"


def test_extractor_records_interaction_summary_for_substantive_turns():
    extractor = MemoryExtractor(capture_interactions=True)
    memories = extractor.extract(
        "How should I structure a FastAPI project for a multi-agent system?",
        assistant_response="You can start by separating routers, services, ...",
    )
    interactions = [m for m in memories if m.memory_type == ExtractedMemoryType.INTERACTION]
    assert len(interactions) == 1
    assert interactions[0].importance_score < 0.5
    assert interactions[0].content.startswith("User discussed:")

    # No assistant response → nothing substantive happened → no interaction memory.
    assert extractor.extract("How should I structure a FastAPI project?") == []


# --------------------------------------------------------------------- ranking


def test_ranker_combines_similarity_importance_and_recency():
    ranker = MemoryRanker(
        similarity_weight=0.5,
        importance_weight=0.3,
        recency_weight=0.2,
        half_life_days=30.0,
        min_score=0.0,
        dedup_threshold=0.99,
    )
    fresh_important = _memory("User is building OmniTasker", importance=0.9, age_days=0)
    old_trivial = _memory("User mentioned tasks once", importance=0.1, age_days=300)

    ranked = ranker.rank(
        [
            MemorySearchResult(memory=old_trivial, score=0.6),  # higher similarity
            MemorySearchResult(memory=fresh_important, score=0.5),
        ]
    )

    # Pure similarity would put old_trivial first; composite ranking flips it.
    assert ranked[0].memory.content == "User is building OmniTasker"
    assert ranked[0].score > ranked[1].score
    assert 0.99 <= ranked[0].recency <= 1.0
    assert ranked[1].recency < 0.01


def test_ranker_filters_low_scores_and_deduplicates_results():
    ranker = MemoryRanker(min_score=0.3, dedup_threshold=0.75)
    keep = _memory("User prefers Python for backend work", importance=0.8)
    near_duplicate = _memory("User prefers Python for the backend work", importance=0.5)
    weak = _memory("User said hello", importance=0.0, age_days=400)

    ranked = ranker.rank(
        [
            MemorySearchResult(memory=keep, score=0.9),
            MemorySearchResult(memory=near_duplicate, score=0.85),
            MemorySearchResult(memory=weak, score=0.05),
        ]
    )

    contents = [r.memory.content for r in ranked]
    assert contents == ["User prefers Python for backend work"]


# ---------------------------------------------------------------------- fusion


def test_fusion_builds_structured_sections():
    builder = MemoryContextBuilder(token_budget=600)
    ranked = [
        RankedMemory(
            memory=_memory("User works at Acme", memory_type="fact", tags=["identity", "work"]),
            similarity=0.9,
            importance=0.9,
            recency=1.0,
            score=0.9,
        ),
        RankedMemory(
            memory=_memory("User prefers dark mode", memory_type="preference", tags=["preference"]),
            similarity=0.8,
            importance=0.8,
            recency=1.0,
            score=0.8,
        ),
        RankedMemory(
            memory=_memory("User discussed: FastAPI structure", memory_type="interaction"),
            similarity=0.7,
            importance=0.3,
            recency=1.0,
            score=0.6,
        ),
    ]

    context = builder.build_memory_context("what should I use?", ranked)

    assert "User Profile Context:" in context
    assert "Key Preferences:" in context
    assert "Relevant Past Memories:" in context
    assert context.index("User works at Acme") > context.index("User Profile Context:")
    assert context.index("User prefers dark mode") > context.index("Key Preferences:")

    prompt = builder.inject_into_prompt("what should I use?", context)
    assert prompt.startswith("### Memory Context")
    assert prompt.rstrip().endswith("what should I use?")


def test_fusion_respects_token_budget_and_empty_input():
    builder = MemoryContextBuilder(token_budget=40)  # ~160 chars
    ranked = [
        RankedMemory(
            memory=_memory(f"User fact number {i} about something moderately long", importance=0.9),
            similarity=0.9,
            importance=0.9,
            recency=1.0,
            score=0.9 - i * 0.01,
        )
        for i in range(20)
    ]

    context = builder.build_memory_context("query", ranked)
    assert len(context) <= 40 * 4
    assert 0 < context.count("- User fact") < 20  # some admitted, weakest dropped

    assert builder.build_memory_context("query", []) == ""
    # An empty context no longer yields the bare query: that path sent no
    # rules, including the one forbidding an invented "Source:" line.
    empty_context_prompt = builder.inject_into_prompt("query", "")
    assert "query" in empty_context_prompt
    assert "do not add a Source line" in empty_context_prompt


# --------------------------------------------- hybrid retrieval + cross-source


@pytest.mark.asyncio
async def test_hybrid_retrieve_and_fuse_blends_memories_and_documents(db_session):
    from app.rag.retrieval.service import RetrievalService

    pipeline = MemoryPipeline(db_session)
    user_id = uuid.uuid4()

    await pipeline.process_interaction(
        "I prefer dark mode over light mode. I'm building a task manager.",
        "Noted!",
        user_id,
    )
    await RetrievalService(db_session, pipeline.embedding_service).ingest_document(
        filename="theme-guide.md",
        content=b"Dark mode themes reduce eye strain and use background color #1e1e2e.",
        content_type="text/markdown",
        owner_id=user_id,
    )

    result = await pipeline.retrieve_and_fuse(
        "which dark mode background color should I use?", user_id
    )

    assert result.memory_count > 0
    assert result.chunk_count > 0
    assert "### User Memory" in result.context
    assert "### Document Context" in result.context
    assert "theme-guide.md" in result.context
    assert any("dark mode" in m.memory.content for m in result.memories)

    prompt = await pipeline.prepare_prompt_hybrid(
        "which dark mode background color should I use?", user_id
    )
    assert prompt.rstrip().endswith("which dark mode background color should I use?")


# ------------------------------------------------------------------- evolution


@pytest.mark.asyncio
async def test_pipeline_skips_duplicates_and_reinforces(db_session):
    pipeline = MemoryPipeline(db_session)
    user_id = uuid.uuid4()

    first = await pipeline.process_interaction("I prefer dark mode.", "Noted!", user_id)
    assert len(first.created) == 1

    second = await pipeline.process_interaction("I prefer dark mode.", "Yes, noted!", user_id)
    assert second.created == []
    assert len(second.skipped) == 1
    assert second.skipped[0].id == first.created[0].id

    memories = (await db_session.execute(select(Memory))).scalars().all()
    assert len(memories) == 1


@pytest.mark.asyncio
async def test_pipeline_resolves_contradiction_in_exclusive_slot(db_session):
    pipeline = MemoryPipeline(db_session)
    user_id = uuid.uuid4()

    first = await pipeline.process_interaction("I live in Berlin.", "Nice city!", user_id)
    assert [m.content for m in first.created] == ["User lives in Berlin"]
    original_id = first.created[0].id

    second = await pipeline.process_interaction("I live in Madrid.", "Great move!", user_id)
    assert second.created == []
    assert len(second.updated) == 1
    assert second.updated[0].id == original_id
    assert second.updated[0].content == "User lives in Madrid"
    assert second.updated[0].memory_metadata["superseded_content"] == "User lives in Berlin"

    memories = (await db_session.execute(select(Memory))).scalars().all()
    assert len(memories) == 1


@pytest.mark.asyncio
async def test_evolution_prunes_stale_low_importance_memories(db_session):
    pipeline = MemoryPipeline(db_session)
    user_id = uuid.uuid4()
    stale = await pipeline.memory_service.create_memory(
        content="User discussed: some long forgotten thing",
        memory_type="interaction",
        owner_id=user_id,
        importance=0.1,
    )
    fresh = await pipeline.memory_service.create_memory(
        content="User works at Acme",
        memory_type="fact",
        owner_id=user_id,
        importance=0.9,
    )
    ancient = datetime.now(UTC) - timedelta(days=400)
    stale.created_at = ancient
    stale.updated_at = ancient
    await db_session.flush()

    pruned = await pipeline.evolution.prune_stale(user_id)

    assert pruned == 1
    remaining = (await db_session.execute(select(Memory))).scalars().all()
    assert [m.id for m in remaining] == [fresh.id]


# ------------------------------------------------------------------- endpoints


@pytest.mark.asyncio
async def test_memory_extract_endpoint(client):
    headers = await _auth_headers(client, "extract@example.com")
    response = await client.post(
        "/api/v1/memory/extract",
        headers=headers,
        json={
            "user_message": "I'm building a research agent. I prefer FastAPI over Flask.",
            "assistant_response": "Great choice!",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == len(body["memories"]) >= 2
    types = {m["memory_type"] for m in body["memories"]}
    assert "summary" in types
    assert "preference" in types
    assert all(0.0 <= m["importance_score"] <= 1.0 for m in body["memories"])


@pytest.mark.asyncio
async def test_memory_store_endpoint_is_duplicate_safe(client):
    headers = await _auth_headers(client, "store@example.com")
    payload = {
        "content": "User prefers concise answers",
        "memory_type": "preference",
        "importance": 0.8,
    }

    first = await client.post("/api/v1/memory/store", headers=headers, json=payload)
    assert first.status_code == 201, first.text
    assert first.json()["action"] == "created"

    second = await client.post("/api/v1/memory/store", headers=headers, json=payload)
    assert second.status_code == 201
    assert second.json()["action"] == "skipped"
    assert second.json()["memory"]["id"] == first.json()["memory"]["id"]


@pytest.mark.asyncio
async def test_memory_process_and_retrieve_end_to_end(client):
    headers = await _auth_headers(client, "e2e@example.com")

    processed = await client.post(
        "/api/v1/memory/process",
        headers=headers,
        json={
            "user_message": (
                "I work at Acme. I prefer dark mode over light mode. "
                "I'm building a task manager with FastAPI."
            ),
            "assistant_response": "Sounds like a solid stack.",
        },
    )
    assert processed.status_code == 200, processed.text
    body = processed.json()
    assert len(body["created"]) >= 3
    assert body["pruned_count"] == 0

    retrieved = await client.get(
        "/api/v1/memory/retrieve",
        headers=headers,
        params={"query": "what UI theme does the user like?", "top_k": 5},
    )
    assert retrieved.status_code == 200, retrieved.text
    body = retrieved.json()
    assert body["results"]
    top_contents = [r["memory"]["content"] for r in body["results"]]
    assert any("dark mode" in content for content in top_contents)
    for result in body["results"]:
        assert set(result) >= {"memory", "similarity", "importance", "recency", "score"}
    assert "### Memory Context" in body["context"]
    assert "dark mode" in body["context"]


@pytest.mark.asyncio
async def test_memory_endpoints_require_auth(client):
    response = await client.post("/api/v1/memory/process", json={"user_message": "I like tests."})
    assert response.status_code == 401
    response = await client.get("/api/v1/memory/retrieve", params={"query": "anything"})
    assert response.status_code == 401


# -------------------------------------------------------------- RAG integration


@pytest.mark.asyncio
async def test_agent_query_injects_memory_context_and_stores_new_memories(client, db_session):
    headers = await _auth_headers(client, "rag@example.com")

    with patch.object(BaseAgent, "_call_llm", new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = "Understood — dark mode it is."
        first = await client.post(
            "/api/v1/agents/query",
            headers=headers,
            json={"query": "Remember that I prefer dark mode over light mode in every app."},
        )
        assert first.status_code == 200, first.text

    stored = (await db_session.execute(select(Memory))).scalars().all()
    assert any("dark mode" in memory.content for memory in stored)

    with patch.object(BaseAgent, "_call_llm", new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = "Given your preference for dark mode, use #1e1e2e."
        second = await client.post(
            "/api/v1/agents/query",
            headers=headers,
            json={"query": "Which background color should my app's theme use, dark mode or light?"},
        )
        assert second.status_code == 200, second.text
        generation_call = None
        for call in mock_llm.call_args_list:
            q = call.kwargs.get("query") or ""
            if (
                "Which background color" in q
                and "extraction assistant" not in q
                and "rewriting assistant" not in q
            ):
                generation_call = call
                break
        assert generation_call is not None, "Generation call not found in mock_llm calls"
        injected_prompt = generation_call.kwargs["query"]
        assert "### User Memory" in injected_prompt
        assert "dark mode" in injected_prompt
        assert injected_prompt.rstrip().endswith(
            "Which background color should my app's theme use, dark mode or light?"
        )
