"""Memory retrieval + context fusion layer — Phase 3 cross-source retrieval.

This layer fills two gaps in the Phase 3 read path:

1. **Hybrid memory retrieval** — vector similarity alone misses queries
   dominated by specific terms (names, versions, technical jargon). This
   layer adds a keyword-overlap signal and combines both into a single
   hybrid score before the composite ranker applies.

2. **Cross-source context fusion** — the existing ``MemoryContextBuilder``
   only fuses memories. This layer also retrieves relevant document chunks
   (via ``EmbeddingService`` vector search on the ``chunks`` table) and
   blends both sources into one LLM-ready context block with per-source
   sections and a shared token budget.

Usage::

    from app.memory.retrieval_fusion import MemoryRetrievalFusionService

    service = MemoryRetrievalFusionService(db)
    result = await service.retrieve_and_fuse(query, user_id)
    # result.context         → fused LLM-ready block
    # result.memories        → RankedMemory list
    # result.chunks          → UnifiedSearchResult list (document chunks)
    # result.memory_count, result.chunk_count

You can also call the stages independently::

    hybrid = service.hybrid_retrieval(query, user_id, top_k=10)
    chunks = service.retrieve_document_chunks(query, user_id, top_k=5)
    context = service.build_cross_source_context(query, hybrid, chunks)
"""

from __future__ import annotations

import json
import math
import re
import uuid
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.attribution.ranker import RecalibratingRanker
from app.core.config import get_settings
from app.core.logging import get_logger
from app.memory.persistent import MemorySearchResult, PersistentMemoryService
from app.memory.ranking import MemoryRanker, RankedMemory
from app.models.rag import Chunk, Document, Embedding
from app.rag.embeddings.service import EmbeddingService
from app.rag.retrieval.context_compressor import ContextCompressor
from app.rag.retrieval.query_rewriter import QueryRewriter
from app.rag.retrieval.reasoning import MultiDocumentReasoner
from app.rag.retrieval.reranker import get_reranker

_CHARS_PER_TOKEN = 4

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Query → source routing
# ---------------------------------------------------------------------------

RetrievalRoute = Literal["documents", "memories", "both"]

# Query mentions the user's uploaded material → answer from documents only;
# injecting personal memories would contaminate a factual document lookup.
_DOC_MARKERS = re.compile(
    r"\b(pdf|resume|resumes|cv|document|documents|doc|docs|file|files|upload|"
    r"uploaded|uploads|attachment|attachments|paper|papers|report|reports|"
    r"knowledge\s*base)\b",
    re.IGNORECASE,
)
# Query is about the user themselves → answer from memory only.
_MEM_MARKERS = re.compile(
    r"\b(remember|remembers|remembered|memory|memories|preference|preferences|"
    r"favorite|favorites|favourite|favourites|personal)\b|\babout\s+me\b|\bmy\s+name\b",
    re.IGNORECASE,
)


def route_query_sources(query: str) -> RetrievalRoute:
    """Decide which retrieval sources a query may draw from.

    Memories and documents are only merged when the query explicitly touches
    both worlds; otherwise one source is used exclusively so document answers
    can't be contaminated by user memories (and vice versa).
    """
    doc_hit = bool(_DOC_MARKERS.search(query))
    mem_hit = bool(_MEM_MARKERS.search(query))
    if doc_hit and mem_hit:
        return "both"
    if doc_hit:
        return "documents"
    if mem_hit:
        return "memories"
    return "both"


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

SourceType = Literal["memory", "document"]


@dataclass(frozen=True)
class UnifiedSearchResult:
    """A cross-source search result with vector, keyword, and hybrid scores."""

    source: SourceType
    content: str
    vector_score: float
    keyword_score: float
    hybrid_score: float
    metadata: dict[str, Any] = field(default_factory=dict)
    source_id: uuid.UUID | None = None
    document_title: str | None = None


@dataclass(frozen=True)
class MemoryRetrievalResult:
    """Combined output from :meth:`retrieve_and_fuse`."""

    query: str
    memories: list[RankedMemory]
    chunks: list[UnifiedSearchResult]
    context: str
    memory_count: int
    chunk_count: int
    route: RetrievalRoute = "both"


# ---------------------------------------------------------------------------
# Hybrid retrieval — adds keyword overlap to vector similarity
# ---------------------------------------------------------------------------


class HybridMemoryRetrieval:
    """Memory retrieval with hybrid vector + keyword scoring.

    Pure pgvector cosine similarity is a weak signal when the query and the
    stored memory share few embedding dimensions but have strong term overlap.
    This wraps :class:`PersistentMemoryService` and re-ranks its results with
    a keyword overlap term.
    """

    def __init__(
        self,
        memory_service: PersistentMemoryService,
        *,
        vector_weight: float | None = None,
        keyword_weight: float | None = None,
    ) -> None:
        total = (vector_weight or 0.0) + (keyword_weight or 0.0)
        if total == 0.0:
            vector_weight = 0.7
            keyword_weight = 0.3
        self.vector_weight = vector_weight if vector_weight is not None else 0.7
        self.keyword_weight = keyword_weight if keyword_weight is not None else 0.3
        self._memory_service = memory_service

    async def hybrid_search(
        self,
        query: str,
        owner_id: uuid.UUID | None,
        top_k: int = 10,
        workspace_ids: list[uuid.UUID] | None = None,
    ) -> list[MemorySearchResult]:
        """Retrieve memories with hybrid (vector + keyword) scoring.

        Over-fetches via vector search, then re-ranks with keyword overlap
        before returning the top ``top_k``. ``workspace_ids`` additionally
        includes team memories shared with those workspaces.
        """
        overfetch = max(top_k * 3, 30)
        raw_results = await self._memory_service.search_memories(
            query=query,
            owner_id=owner_id,
            workspace_ids=workspace_ids,
            top_k=overfetch,
            score_threshold=0.0,
        )
        if not raw_results:
            return []

        # Topical terms only — same reason as document retrieval: overlap on
        # filler words is not evidence that a memory is about the query.
        query_tokens = _content_tokens(query)
        if not query_tokens:
            return sorted(raw_results, key=lambda r: r.score, reverse=True)[:top_k]

        scored: list[tuple[MemorySearchResult, float]] = []
        for result in raw_results:
            kw_score = _keyword_overlap(query_tokens, result.memory.content)
            vector_score = max(result.score, 0.0)
            hybrid = self.vector_weight * vector_score + self.keyword_weight * kw_score
            scored.append((result, hybrid))

        scored.sort(key=lambda pair: pair[1], reverse=True)
        return [pair[0] for pair in scored[:top_k]]


# ---------------------------------------------------------------------------
# Document chunk retriever
# ---------------------------------------------------------------------------


class DocumentChunkRetriever:
    """Retrieves relevant document chunks via vector similarity and keyword overlap.

    Queries the ``chunks`` table joined with ``documents`` and ``embeddings``,
    filtered by ``owner_id``. Works with both Postgres (pgvector ``<=>``) and
    SQLite (in-memory cosine).
    """

    def __init__(
        self,
        db: AsyncSession,
        embedding_service: EmbeddingService | None = None,
        *,
        vector_weight: float | None = None,
        keyword_weight: float | None = None,
    ) -> None:
        self.db = db
        self.embedding_service = embedding_service or EmbeddingService()
        total = (vector_weight or 0.0) + (keyword_weight or 0.0)
        if total == 0.0:
            vector_weight = 0.7
            keyword_weight = 0.3
        self.vector_weight = vector_weight if vector_weight is not None else 0.7
        self.keyword_weight = keyword_weight if keyword_weight is not None else 0.3

    @property
    def _is_postgres(self) -> bool:
        try:
            return self.db.sync_session.get_bind().dialect.name == "postgresql"
        except Exception:
            return False

    async def search(
        self,
        query: str,
        owner_id: uuid.UUID | None,
        top_k: int = 5,
    ) -> list[UnifiedSearchResult]:
        """Hybrid chunk search: vector + BM25 → RRF merge → rerank → top-k.

        Both retrievers over-fetch; their rankings are fused with Reciprocal
        Rank Fusion, low-evidence candidates are dropped, and a reranker
        (cross encoder when enabled, lexical otherwise) orders the survivors.
        """
        query_vector = await self.embedding_service.embed_query(query)
        overfetch = max(top_k * 3, 15)

        if self._is_postgres:
            vector_results = await self._search_postgres(query_vector, owner_id, overfetch)
        else:
            vector_results = await self._search_python(query_vector, owner_id, overfetch)

        keyword_ranking = self._bm25_ranking(query, vector_results, owner_id)
        if self._is_postgres:
            # Full-text search can surface chunks vector search missed entirely.
            extra = await self._keyword_postgres(query, owner_id, overfetch)
            known = {r.source_id for r in vector_results}
            fresh = [r for r in extra if r.source_id not in known]
            vector_results = vector_results + fresh
            keyword_ranking = self._bm25_ranking(query, vector_results, owner_id)

        if not vector_results:
            return []

        # Topical terms only: matching on "is"/"to"/"you" is not evidence that
        # a chunk is about the question.
        query_tokens = _content_tokens(query)
        fused = _rrf_merge(
            vector_ranking=[r.source_id for r in vector_results],
            keyword_ranking=keyword_ranking,
        )

        settings = get_settings()
        candidates: list[UnifiedSearchResult] = []
        max_rrf = max(fused.values()) if fused else 1.0
        for r in vector_results:
            kw_score = _keyword_overlap(query_tokens, r.content) if query_tokens else 0.0
            vec_score = max(r.vector_score, 0.0)
            # Absolute relevance: how well this chunk matches *the query*,
            # independent of what else happened to be retrieved. The strongest
            # of the two signals wins rather than the average, so a chunk that
            # is a strong lexical match but a weak embedding match (or the
            # reverse) still survives.
            relevance = max(vec_score, kw_score)
            if relevance < settings.rag_min_relevance:
                continue
            # RRF consensus is kept for *ordering* only — it is a rank
            # statistic, so it says which candidate is best, never whether any
            # of them is good.
            rrf_norm = fused.get(r.source_id, 0.0) / max_rrf if max_rrf else 0.0
            candidates.append(
                UnifiedSearchResult(
                    source=r.source,
                    content=r.content,
                    vector_score=vec_score,
                    keyword_score=kw_score,
                    # Absolute, not rank-normalised: this number is shown to
                    # users as a confidence, and a rank statistic would read
                    # ~100% for the best of a uniformly irrelevant set.
                    hybrid_score=0.7 * relevance + 0.3 * rrf_norm,
                    metadata=r.metadata,
                    source_id=r.source_id,
                    document_title=r.document_title,
                )
            )
        if not candidates:
            # Nothing was relevant. Returning the least-bad chunk here is what
            # made off-topic questions come back cited to unrelated documents.
            return []

        # Rerank the fused candidate pool; final score blends the reranker's
        # relevance with the RRF consensus so neither signal dominates alone.
        reranker = get_reranker()
        rerank_scores = reranker.score(query, [c.content for c in candidates])
        max_rr = max(rerank_scores) if rerank_scores and max(rerank_scores) > 0 else 1.0
        # Phase 6: recalibrate from measured outcomes when weights exist.
        # Returns None when disabled or untrained, leaving ranking unchanged.
        recalibrator = await RecalibratingRanker.load(self.db)
        final: list[UnifiedSearchResult] = []
        for position, (c, rr) in enumerate(zip(candidates, rerank_scores, strict=False)):
            # Weighted toward the absolute score: the reranker's output is
            # normalised by the best candidate, so on its own it would restore
            # exactly the "top of a bad set looks excellent" problem.
            blended = 0.7 * c.hybrid_score + 0.3 * (rr / max_rr)
            if recalibrator is not None:
                blended = recalibrator.apply(
                    blended,
                    vector_score=c.vector_score,
                    keyword_score=c.keyword_score,
                    hybrid_score=c.hybrid_score,
                    rank=position,
                    document_id=(c.metadata or {}).get("document_id"),
                )
            final.append(
                UnifiedSearchResult(
                    source=c.source,
                    content=c.content,
                    vector_score=c.vector_score,
                    keyword_score=c.keyword_score,
                    hybrid_score=blended,
                    metadata=c.metadata,
                    source_id=c.source_id,
                    document_title=c.document_title,
                )
            )
        final.sort(key=lambda r: r.hybrid_score, reverse=True)
        # Re-apply the floor after blending. Reranking and recalibration can
        # both pull a score down, and a chunk that no longer clears the bar
        # should not be handed to the model just because it did before.
        return [r for r in final if r.hybrid_score >= settings.rag_min_relevance][:top_k]

    def _bm25_ranking(
        self,
        query: str,
        candidates: list[UnifiedSearchResult],
        owner_id: uuid.UUID | None,
    ) -> list[uuid.UUID | None]:
        """BM25 ranking of the candidate pool (ids ordered best-first)."""
        query_terms = list(_tokenize(query))
        if not query_terms or not candidates:
            return []
        docs = [list(re.findall(r"[a-z0-9]+", c.content.lower())) for c in candidates]
        n = len(docs)
        avgdl = sum(len(d) for d in docs) / max(n, 1)
        k1, b = 1.5, 0.75

        def idf(term: str) -> float:
            df = sum(1 for d in docs if term in d)
            return math.log(1 + (n - df + 0.5) / (df + 0.5))

        scores: list[tuple[uuid.UUID | None, float]] = []
        for c, d in zip(candidates, docs, strict=False):
            score = 0.0
            dl = len(d) or 1
            for term in query_terms:
                tf = d.count(term)
                if tf == 0:
                    continue
                score += idf(term) * (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * dl / avgdl))
            if score > 0:
                scores.append((c.source_id, score))
        scores.sort(key=lambda pair: pair[1], reverse=True)
        return [source_id for source_id, _ in scores]

    async def _keyword_postgres(
        self,
        query: str,
        owner_id: uuid.UUID | None,
        limit: int,
    ) -> list[UnifiedSearchResult]:
        """Postgres full-text candidates that vector search may have missed."""
        where = ["d.owner_id IS NOT NULL"]
        params: dict[str, Any] = {"query": query, "limit": limit}
        if owner_id is not None:
            where.append("d.owner_id = :owner_id")
            params["owner_id"] = owner_id
        sql = text(
            f"""
            SELECT
                c.id AS chunk_id,
                d.id AS document_id,
                d.filename AS filename,
                c.text AS text,
                d.doc_metadata AS doc_metadata,
                c.chunk_metadata AS chunk_metadata,
                ts_rank_cd(
                    to_tsvector('english', c.text),
                    plainto_tsquery('english', :query)
                ) AS score
            FROM chunks c
            JOIN documents d ON d.id = c.document_id
            WHERE {" AND ".join(where)}
              AND to_tsvector('english', c.text) @@ plainto_tsquery('english', :query)
            ORDER BY score DESC
            LIMIT :limit
            """
        )
        rows = (await self.db.execute(sql, params)).mappings().all()
        return [
            UnifiedSearchResult(
                source="document",
                content=row["text"],
                vector_score=0.0,
                keyword_score=float(row["score"]),
                hybrid_score=0.0,
                metadata={
                    **(row["doc_metadata"] or {}),
                    **(row["chunk_metadata"] or {}),
                    "document_id": str(row["document_id"]),
                },
                source_id=row["chunk_id"],
                document_title=row["filename"],
            )
            for row in rows
        ]

    async def _search_postgres(
        self,
        query_vector: list[float],
        owner_id: uuid.UUID | None,
        limit: int,
    ) -> list[UnifiedSearchResult]:
        where = ["d.owner_id IS NOT NULL"]
        params: dict[str, Any] = {
            "query_vector": json.dumps(query_vector, separators=(",", ":")),
            "limit": limit,
        }
        if owner_id is not None:
            where.append("d.owner_id = :owner_id")
            params["owner_id"] = owner_id

        sql = text(
            f"""
            SELECT
                c.id AS chunk_id,
                d.id AS document_id,
                d.filename AS filename,
                c.text AS text,
                d.doc_metadata AS doc_metadata,
                c.chunk_metadata AS chunk_metadata,
                1 - (e.embedding <=> CAST(:query_vector AS vector)) AS score
            FROM chunks c
            JOIN documents d ON d.id = c.document_id
            JOIN embeddings e ON e.chunk_id = c.id
            WHERE {" AND ".join(where)}
            ORDER BY e.embedding <=> CAST(:query_vector AS vector)
            LIMIT :limit
            """
        )
        rows = (await self.db.execute(sql, params)).mappings().all()
        return [
            UnifiedSearchResult(
                source="document",
                content=row["text"],
                vector_score=float(row["score"]),
                keyword_score=0.0,
                hybrid_score=float(row["score"]),
                metadata={
                    **(row["doc_metadata"] or {}),
                    **(row["chunk_metadata"] or {}),
                    "document_id": str(row["document_id"]),
                },
                source_id=row["chunk_id"],
                document_title=row["filename"],
            )
            for row in rows
        ]

    async def _search_python(
        self,
        query_vector: list[float],
        owner_id: uuid.UUID | None,
        limit: int,
    ) -> list[UnifiedSearchResult]:
        stmt = (
            select(Embedding, Chunk, Document)
            .join(Chunk, Chunk.id == Embedding.chunk_id)
            .join(Document, Document.id == Chunk.document_id)
        )
        if owner_id is not None:
            stmt = stmt.where(Document.owner_id == owner_id)
        rows = (await self.db.execute(stmt)).all()

        scored: list[UnifiedSearchResult] = []
        for embedding_row, chunk, document in rows:
            vec_score = _cosine(query_vector, embedding_row.embedding)
            scored.append(
                UnifiedSearchResult(
                    source="document",
                    content=chunk.text,
                    vector_score=vec_score,
                    keyword_score=0.0,
                    hybrid_score=vec_score,
                    metadata={
                        **(document.doc_metadata or {}),
                        **(chunk.chunk_metadata or {}),
                        "document_id": str(document.id),
                    },
                    source_id=chunk.id,
                    document_title=document.filename,
                )
            )
        scored.sort(key=lambda r: r.vector_score, reverse=True)
        return scored[:limit]


# ---------------------------------------------------------------------------
# Cross-source context fusion
# ---------------------------------------------------------------------------


class CrossSourceContextFusion:
    """Builds an LLM-ready context block from memories and document chunks.

    Sections::

        ### User Memory (long-term knowledge about this user)
        User Profile:
        - ...
        Key Preferences:
        - ...
        Relevant Past Memories:
        - ...

        ### Document Context (from ingested documents)
        From <filename>:
        - ...

    Token budget is shared across both sources, allocated proportionally:
    memories get ``memory_share``, document chunks get ``1 - memory_share``.
    """

    _HEADER_MEMORY = "### User Memory (long-term knowledge about this user)"
    _HEADER_TEAM = "### Team Memory (shared knowledge in your workspaces)"
    _HEADER_DOCUMENTS = "### Document Context (from ingested documents)"
    _PROFILE_SECTION = "User Profile:"
    _PREFERENCES_SECTION = "Key Preferences:"
    _MEMORIES_SECTION = "Relevant Past Memories:"
    _TEAM_SECTION = "Shared Team Knowledge:"
    _DOCUMENTS_SECTION = "From {filename}:"
    _BUDGET_MEMORY_SHARE = 0.6
    _PROFILE_TYPES: ClassVar[set[str]] = {"fact", "semantic"}
    _PREFERENCE_TYPES: ClassVar[set[str]] = {"preference"}

    def __init__(
        self,
        *,
        token_budget: int | None = None,
        memory_budget_share: float | None = None,
    ) -> None:
        settings = get_settings()
        self.token_budget = (
            token_budget if token_budget is not None else settings.memory_context_token_budget
        )
        if memory_budget_share is not None:
            self._BUDGET_MEMORY_SHARE = max(0.3, min(0.8, memory_budget_share))

    def build(
        self,
        user_query: str,
        memories: list[RankedMemory],
        chunks: list[UnifiedSearchResult],
    ) -> str:
        """Fuse memories and document chunks into one structured context block.

        Returns the fused block (empty string if nothing fits the budget).
        """
        parts: list[str] = []
        memory_budget_chars = int(self.token_budget * self._BUDGET_MEMORY_SHARE * _CHARS_PER_TOKEN)
        doc_budget_chars = int(
            self.token_budget * (1 - self._BUDGET_MEMORY_SHARE) * _CHARS_PER_TOKEN
        )

        # Ordering mirrors the retrieval hierarchy: the user's own long-term
        # memory first, then shared team memory, then documents. Team memory
        # is a distinct trust/scope tier, so it gets its own labelled section.
        personal = [m for m in memories if m.memory.workspace_id is None]
        team = [m for m in memories if m.memory.workspace_id is not None]
        if team:
            personal_budget = int(memory_budget_chars * 0.6)
            team_budget = memory_budget_chars - personal_budget
        else:
            personal_budget = memory_budget_chars
            team_budget = 0

        memory_block = self._build_memory_block(personal, personal_budget)
        if memory_block:
            parts.append(memory_block)

        team_block = self._build_team_memory_block(team, team_budget)
        if team_block:
            parts.append(team_block)

        doc_block = self._build_document_block(chunks, doc_budget_chars)
        if doc_block:
            parts.append(doc_block)

        return "\n\n".join(parts)

    def _build_team_memory_block(self, memories: list[RankedMemory], budget_chars: int) -> str:
        """Render shared team memories as a single budget-bounded section."""
        if not memories or budget_chars <= 0:
            return ""
        used = len(self._HEADER_TEAM) + 1 + len(self._TEAM_SECTION) + 1
        lines: list[str] = []
        for ranked in memories:
            line = f"- {ranked.memory.content.strip()}"
            cost = len(line) + 1
            if used + cost > budget_chars:
                break
            lines.append(line)
            used += cost
        if not lines:
            return ""
        return "\n".join([self._HEADER_TEAM, self._TEAM_SECTION, *lines])

    def _build_memory_block(self, memories: list[RankedMemory], budget_chars: int) -> str:
        if not memories:
            return ""

        sections: dict[str, list[str]] = {
            self._PROFILE_SECTION: [],
            self._PREFERENCES_SECTION: [],
            self._MEMORIES_SECTION: [],
        }
        used = len(self._HEADER_MEMORY) + 1

        for ranked in memories:
            line = f"- {ranked.memory.content.strip()}"
            section = self._memory_section_for(ranked)
            cost = len(line) + 1 + (len(section) + 1 if not sections[section] else 0)
            if used + cost > budget_chars:
                break
            sections[section].append(line)
            used += cost

        parts: list[str] = [self._HEADER_MEMORY]
        for title, lines in sections.items():
            if lines:
                parts.append(title)
                parts.extend(lines)
        if len(parts) == 1:
            return ""
        return "\n".join(parts)

    def _build_document_block(self, chunks: list[UnifiedSearchResult], budget_chars: int) -> str:
        if not chunks:
            return ""

        sections: dict[str, list[str]] = {}
        used = len(self._HEADER_DOCUMENTS) + 1

        for chunk in chunks:
            filename = chunk.document_title or "document"
            section = self._DOCUMENTS_SECTION.format(filename=filename)
            line = f"  - {chunk.content.strip()[:200]}"
            if section not in sections:
                sections[section] = []
            cost = len(line) + 1 + (len(section) + 1 if not sections[section] else 0)
            if used + cost > budget_chars:
                break
            sections[section].append(line)
            used += cost

        parts: list[str] = [self._HEADER_DOCUMENTS]
        for title, lines in sections.items():
            if lines:
                parts.append(title)
                parts.extend(lines)
        if len(parts) == 1:
            return ""
        return "\n".join(parts)

    def _memory_section_for(self, ranked: RankedMemory) -> str:
        memory_type = ranked.memory.memory_type
        tags = set((ranked.memory.memory_metadata or {}).get("tags", []))
        if memory_type in self._PREFERENCE_TYPES or "preference" in tags:
            return self._PREFERENCES_SECTION
        if memory_type in self._PROFILE_TYPES and (
            not tags or tags & {"identity", "work", "skill", "tooling", "habit"}
        ):
            return self._PROFILE_SECTION
        return self._MEMORIES_SECTION

    def inject_into_prompt(
        self, user_query: str, context: str, route: RetrievalRoute = "both"
    ) -> str:
        """Prepend the fused context block plus grounding rules to the query."""
        return build_grounded_prompt(user_query, context, route)


# ---------------------------------------------------------------------------
# Top-level orchestrator
# ---------------------------------------------------------------------------


class MemoryRetrievalFusionService:
    """Unified retrieval + fusion — memories and document chunks, hybrid scored.

    Composition::

        HybridMemoryRetrieval  ──┐
                                 ├── CrossSourceContextFusion → fused context
        DocumentChunkRetriever  ──┘
    """

    def __init__(
        self,
        db: AsyncSession,
        embedding_service: EmbeddingService | None = None,
        llm_caller: Callable[[str], Coroutine[Any, Any, str]] | None = None,
    ) -> None:
        self.db = db
        self.embedding_service = embedding_service or EmbeddingService()
        memory_service = PersistentMemoryService(db, self.embedding_service)
        self.hybrid_retrieval = HybridMemoryRetrieval(memory_service)
        self.chunk_retriever = DocumentChunkRetriever(db, self.embedding_service)
        self.ranker = MemoryRanker()
        self.fusion = CrossSourceContextFusion()
        self.query_rewriter = QueryRewriter(llm_caller)
        self.compressor = ContextCompressor(
            token_budget=get_settings().rag_compression_token_budget
        )
        self.reasoner = MultiDocumentReasoner()

    async def retrieve_and_fuse(
        self,
        query: str,
        user_id: uuid.UUID | None,
        *,
        memory_top_k: int = 10,
        chunk_top_k: int = 5,
        history: list[dict[str, str]] | None = None,
        workspace_ids: list[uuid.UUID] | None = None,
    ) -> MemoryRetrievalResult:
        """Full pipeline: hybrid memory retrieval → rank → chunk retrieval → fuse.

        This is the primary entry point for the read path. When
        ``workspace_ids`` is supplied, team memories shared with those
        workspaces are retrieved alongside the user's own long-term memories
        and rendered in a dedicated ``### Team Memory`` context section. The
        caller must pass only workspaces the user may read.
        """
        settings = get_settings()

        # Query rewriting uses only the real conversation history supplied by
        # the caller — long-term memories are not conversation turns and must
        # not be fabricated into one.
        rewritten_queries = await self.query_rewriter.rewrite(query, history)
        search_query = rewritten_queries[0] if rewritten_queries else query

        # Source routing: document-scoped queries never receive memory
        # context, and memory-scoped queries never receive document chunks.
        route = route_query_sources(query)

        ranked_memories: list[RankedMemory] = []
        if route != "documents":
            raw_hybrid = await self.hybrid_retrieval.hybrid_search(
                query=search_query,
                owner_id=user_id,
                top_k=memory_top_k,
                workspace_ids=workspace_ids,
            )
            ranked_memories = self.ranker.rank(
                raw_hybrid,
                top_k=settings.memory_retrieval_top_k,
            )

        chunks: list[UnifiedSearchResult] = []
        if route != "memories":
            chunks = await self.chunk_retriever.search(
                query=search_query,
                owner_id=user_id,
                top_k=chunk_top_k * 3,
            )

        chunk_dicts = []
        for c in chunks:
            chunk_dicts.append(
                {
                    "content": c.content,
                    "source_id": c.source_id,
                    "document_title": c.document_title,
                    "vector_score": c.vector_score,
                    "keyword_score": c.keyword_score,
                    "hybrid_score": c.hybrid_score,
                    "metadata": c.metadata,
                    "source": c.source,
                }
            )

        compressed_dicts = self.compressor.compress_chunks(search_query, chunk_dicts)

        compressed_chunks = []
        for c in compressed_dicts:
            compressed_chunks.append(
                UnifiedSearchResult(
                    source=c["source"],
                    content=c["content"],
                    vector_score=c["vector_score"],
                    keyword_score=c["keyword_score"],
                    hybrid_score=c["hybrid_score"],
                    metadata=c["metadata"],
                    source_id=c["source_id"],
                    document_title=c["document_title"],
                )
            )

        reasoning_instructions = self.reasoner.reason(
            search_query, ranked_memories, compressed_chunks
        )

        context = self.fusion.build(search_query, ranked_memories, compressed_chunks)

        if reasoning_instructions:
            context = f"{reasoning_instructions}\n\n{context}"

        return MemoryRetrievalResult(
            query=query,
            memories=ranked_memories,
            chunks=compressed_chunks,
            context=context,
            memory_count=len(ranked_memories),
            chunk_count=len(compressed_chunks),
            route=route,
        )

    def fuse_context(
        self,
        query: str,
        memories: list[RankedMemory],
        chunks: list[UnifiedSearchResult],
    ) -> str:
        """Standalone fusion — accepts pre-retrieved results."""
        return self.fusion.build(query, memories, chunks)

    def make_prompt(self, query: str, context: str) -> str:
        """Inject fused context block into the user query."""
        return self.fusion.inject_into_prompt(query, context)


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------


# Response-hygiene rules shared by every grounded prompt: internal context
# machinery must never surface in the user-facing answer.
_HYGIENE_RULES = (
    "Response rules:\n"
    "- Never mention or quote the context sections, their headings, or labels "
    'such as "User Memory", "User Profile", "Memory Context", "Document '
    'Context", "chunks", or "retrieved context".\n'
    '- Never describe your own process (no "synthesizing", "based on the '
    'provided context", "according to my memory", or similar).\n'
    "- Cite only real uploaded document filenames; never invent source names. "
    "If no document was used, do not add a Source line at all.\n"
    "- Write only the final answer, in a natural tone."
)

_GROUNDING_RULES = (
    "Grounding rules (mandatory):\n"
    "- Answer ONLY with information present in the context above.\n"
    "- Do not guess, infer, or add anything that is not explicitly there — "
    "no invented skills, projects, names, dates, or numbers.\n"
    "- If the answer is not present in the context above, reply exactly: "
    '"I cannot find that information in the uploaded sources."\n'
    "- When you use a document, cite it at the end of the answer as "
    '"Source: <filename>" (one line per document used).'
)


def build_grounded_prompt(user_query: str, context: str, route: RetrievalRoute = "both") -> str:
    """Compose the final LLM prompt: context + route-appropriate rules + query.

    Document-scoped queries get strict grounding (answer only from retrieved
    chunks, refuse when absent); every route gets the hygiene rules that stop
    internal labels and chain-of-thought from leaking into responses.
    """
    if not context:
        if route == "documents":
            # The user asked about their documents and retrieval found
            # nothing — the model must say so rather than improvise.
            return (
                "No relevant content was found in the user's uploaded documents "
                "for this query.\n\n"
                'Reply exactly: "I cannot find that information in the uploaded '
                'sources."\n\n'
                f"Current User Query:\n{user_query}"
            )
        # Nothing relevant was retrieved and the question was not about the
        # user's documents, so answer from general knowledge. The hygiene
        # rules still apply — this is the path where a stray "Source:" line is
        # *most* likely, because the model has no context to anchor it and
        # earlier turns may have established the habit. Returning the bare
        # query here (as this previously did) dropped the one instruction
        # telling it not to invent a citation.
        return (
            "No documents or memories were retrieved for this query, and none "
            "are needed - answer from your own general knowledge.\n\n"
            "Do not cite any source, and do not add a Source line: nothing was "
            "used. Do not refer to the user's uploaded documents at all.\n\n"
            f"{_HYGIENE_RULES}\n\nCurrent User Query:\n{user_query}"
        )

    rules = [_HYGIENE_RULES]
    if route == "documents":
        rules.insert(0, _GROUNDING_RULES)
    else:
        rules.insert(
            0,
            "Use the context above only when it is relevant to the request. "
            "Do not state anything about the user's documents that is not in "
            "the context.",
        )
    rules_text = "\n\n".join(rules)
    return f"{context}\n\n{rules_text}\n\nCurrent User Query:\n{user_query}"


# Words that carry no topical signal. Without this list, "which is better ai
# agent according to you" shares {is, to, you} with essentially every English
# document, scoring 0.375 overlap against text about nothing of the kind — and
# that alone was enough to drag irrelevant chunks past the confidence gate.
_STOPWORDS = frozenset(
    [
        "a",
        "about",
        "above",
        "after",
        "again",
        "against",
        "all",
        "am",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "because",
        "been",
        "before",
        "being",
        "below",
        "between",
        "both",
        "but",
        "by",
        "can",
        "cannot",
        "could",
        "did",
        "do",
        "does",
        "doing",
        "down",
        "during",
        "each",
        "few",
        "for",
        "from",
        "further",
        "had",
        "has",
        "have",
        "having",
        "he",
        "her",
        "here",
        "hers",
        "herself",
        "him",
        "himself",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "itself",
        "me",
        "more",
        "most",
        "my",
        "myself",
        "no",
        "nor",
        "not",
        "of",
        "off",
        "on",
        "once",
        "only",
        "or",
        "other",
        "ought",
        "our",
        "ours",
        "ourselves",
        "out",
        "over",
        "own",
        "same",
        "she",
        "should",
        "so",
        "some",
        "such",
        "than",
        "that",
        "the",
        "their",
        "theirs",
        "them",
        "themselves",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "to",
        "too",
        "under",
        "until",
        "up",
        "very",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "whom",
        "why",
        "with",
        "would",
        "you",
        "your",
        "yours",
        "yourself",
        "yourselves",
    ]
)


def _tokenize(text: str) -> set[str]:
    """All word tokens, stopwords included. Used where raw terms matter."""
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _content_tokens(text: str) -> set[str]:
    """Topical tokens only — stopwords and bare digits removed.

    Relevance decisions use this rather than :func:`_tokenize`, so that
    matching on filler words cannot masquerade as subject-matter overlap.
    """
    return {t for t in _tokenize(text) if t not in _STOPWORDS and not t.isdigit() and len(t) > 1}


def _keyword_overlap(query_tokens: set[str], content: str) -> float:
    """Share of the query's *topical* terms that appear in the content.

    Divides by the query's token count rather than the union, so a short
    query is not penalised for the document being long. Returns 0.0 when the
    query is all stopwords — an honest answer, since such a query expresses no
    topic to match on.
    """
    if not query_tokens:
        return 0.0
    content_terms = _content_tokens(content)
    if not content_terms:
        return 0.0
    return len(query_tokens & content_terms) / len(query_tokens)


def _rrf_merge(
    vector_ranking: list[uuid.UUID | None],
    keyword_ranking: list[uuid.UUID | None],
    *,
    k: int = 60,
) -> dict[uuid.UUID | None, float]:
    """Reciprocal Rank Fusion: score(d) = Σ 1 / (k + rank_i(d))."""
    fused: dict[uuid.UUID | None, float] = {}
    for ranking in (vector_ranking, keyword_ranking):
        for rank, source_id in enumerate(ranking, start=1):
            fused[source_id] = fused.get(source_id, 0.0) + 1.0 / (k + rank)
    return fused


def _cosine(left: list[float], right: list[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right, strict=False))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot / (left_norm * right_norm)
