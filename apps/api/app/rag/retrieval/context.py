"""Document retrieval and prompt context for a research turn.

Retrieves the user's document chunks (hybrid vector + keyword, reranked and
confidence-gated), compresses them into one budget-bounded context block, and
builds the grounded prompt that refuses document questions with no evidence.

Usage::

    from app.rag.retrieval.context import ContextRetriever

    result = await ContextRetriever(db).retrieve(query, user_id)
    # result.context   → LLM-ready document block
    # result.chunks    → the exact excerpts that fit the budget
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import uuid
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.rag import Chunk, Document, Embedding
from app.rag.embeddings.service import EmbeddingService
from app.rag.retrieval.context_compressor import ContextCompressor
from app.rag.retrieval.query_rewriter import QueryRewriter
from app.rag.retrieval.reasoning import MultiDocumentReasoner
from app.rag.retrieval.reranker import get_reranker
from app.rag.vector_backend import (
    LodestoneClient,
    default_client,
    lodestone_enabled,
    lodestone_search,
)

_CHARS_PER_TOKEN = 4
# Bullet prefix each quoted document chunk is rendered with.
_DOCUMENT_LINE_PREFIX = "  - "

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Query → source routing
# ---------------------------------------------------------------------------

# "documents": the query names the user's material, so answer strictly from it.
# "both": use documents when relevant, otherwise answer from general knowledge.
# (The name predates the removal of memory; stored attribution runs use it.)
RetrievalRoute = Literal["documents", "both"]

# Query mentions the user's uploaded material → answer from documents only.
#
# Real users rarely say "document". They say "my resume", "the handbook", "the
# slides", "according to the spec". Matching only the literal words for the
# container ("pdf", "file", "document") sent most genuine document questions
# down the "both" route, where neither the strict grounding rules nor the
# citation requirement applied.
_DOC_MARKERS = re.compile(
    r"\b(pdf|pdfs|resume|resumes|cv|cvs|document|documents|doc|docs|file|files|"
    r"upload|uploaded|uploads|attachment|attachments|attached|paper|papers|"
    r"report|reports|handbook|manual|manuals|spec|specs|specification|"
    r"contract|contracts|invoice|invoices|policy|policies|guide|guides|"
    r"slide|slides|deck|transcript|transcripts|article|articles|"
    r"notes|readme|whitepaper|datasheet)\b"
    r"|\bknowledge\s*base\b"
    r"|\baccording\s+to\s+the\b"
    r"|\b(?:in|from|per)\s+the\s+(?:attached|uploaded|above)\b"
    r"|\bwhat\s+does\s+it\s+say\b",
    re.IGNORECASE,
)


def route_query_sources(query: str) -> RetrievalRoute:
    """Decide whether a query must be answered strictly from documents."""
    return "documents" if _DOC_MARKERS.search(query) else "both"


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

SourceType = Literal["document"]


@dataclass(frozen=True)
class UnifiedSearchResult:
    """A document chunk search result with vector, keyword, and hybrid scores."""

    source: SourceType
    content: str
    vector_score: float
    keyword_score: float
    hybrid_score: float
    metadata: dict[str, Any] = field(default_factory=dict)
    source_id: uuid.UUID | None = None
    document_title: str | None = None


@dataclass(frozen=True)
class RetrievalResult:
    """Output of :meth:`ContextRetriever.retrieve`."""

    query: str
    chunks: list[UnifiedSearchResult]
    context: str
    chunk_count: int
    route: RetrievalRoute = "both"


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
        lodestone: LodestoneClient | None = None,
    ) -> None:
        self.db = db
        self.embedding_service = embedding_service or EmbeddingService()
        # Set only when VECTOR_BACKEND=lodestone (or a test passes one in).
        self.lodestone = lodestone or (default_client() if lodestone_enabled() else None)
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

        if self.lodestone is not None:
            pool = await self._search_lodestone(query_vector, owner_id, overfetch)
            if self._is_postgres:
                extra = await self._keyword_postgres(query, owner_id, overfetch)
                known = {r.source_id for r in pool}
                pool = pool + [r for r in extra if r.source_id not in known]
        elif self._is_postgres:
            pool = await self._search_postgres(query_vector, owner_id, overfetch)
            # Full-text search can surface chunks vector search missed entirely.
            extra = await self._keyword_postgres(query, owner_id, overfetch)
            known = {r.source_id for r in pool}
            pool = pool + [r for r in extra if r.source_id not in known]
        else:
            pool = await self._search_python(query_vector, owner_id, overfetch)

        # The same passage uploaded twice is one piece of evidence, not two.
        # Left in, duplicates consume top_k slots and the prompt's character
        # budget that distinct content needs.
        pool = _dedupe_by_content(pool)

        if not pool:
            return []

        keyword_ranking = self._bm25_ranking(query, pool, owner_id)

        # Terms that could actually appear in an answering passage — no
        # stopwords ("is"/"to"/"you"), and no words naming the corpus or the
        # request itself. See :func:`_topic_tokens`.
        query_tokens = _topic_tokens(query)
        fused = _rrf_merge(
            vector_ranking=[r.source_id for r in pool],
            keyword_ranking=keyword_ranking,
        )

        settings = get_settings()
        candidates: list[UnifiedSearchResult] = []
        # Absolute relevance per candidate, kept alongside so the final
        # admission decision can use it instead of the blended score.
        relevance_by_candidate: list[float] = []
        max_rrf = max(fused.values()) if fused else 1.0
        for r in pool:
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
            relevance_by_candidate.append(relevance)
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
        passages = [c.content for c in candidates]
        rerank_scores = await asyncio.to_thread(lambda: get_reranker().score(query, passages))
        max_rr = max(rerank_scores) if rerank_scores and max(rerank_scores) > 0 else 1.0
        final: list[tuple[float, UnifiedSearchResult]] = []
        for position, (c, rr) in enumerate(zip(candidates, rerank_scores, strict=False)):
            # Weighted toward the absolute score: the reranker's output is
            # normalised by the best candidate, so on its own it would restore
            # exactly the "top of a bad set looks excellent" problem.
            blended = 0.7 * c.hybrid_score + 0.3 * (rr / max_rr)
            final.append(
                (
                    relevance_by_candidate[position],
                    UnifiedSearchResult(
                        source=c.source,
                        content=c.content,
                        vector_score=c.vector_score,
                        keyword_score=c.keyword_score,
                        hybrid_score=blended,
                        metadata=c.metadata,
                        source_id=c.source_id,
                        document_title=c.document_title,
                    ),
                )
            )
        final.sort(key=lambda pair: pair[1].hybrid_score, reverse=True)
        # Admission stays on absolute relevance; only the *ordering* uses the
        # blended score. Re-applying the floor to `blended` compared two
        # different scales: `blended` mixes in RRF and reranker terms that are
        # rank statistics normalised across the candidate set, so a chunk that
        # genuinely matched the query could be dropped for the unrelated reason
        # that it placed mid-pack among its peers.
        return [result for relevance, result in final if relevance >= settings.rag_min_relevance][
            :top_k
        ]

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
        """Postgres full-text candidates that vector search may have missed.

        The query is turned into an **OR** of its topical terms. ``plainto_tsquery``
        (and ``websearch_to_tsquery``) AND every term together, so a chunk had to
        contain *all* of them to match at all: "What programming languages does the
        resume list?" compiled to ``'program' & 'languag' & 'resum' & 'list'`` and
        matched nothing in a corpus whose skills section reads "Languages: Python,
        Kotlin, TypeScript, C++". That made the keyword half of hybrid search dead
        weight for every multi-word question. OR is the correct semantics here
        anyway — this arm proposes candidates, and ``ts_rank_cd`` plus the
        relevance floor downstream decide which survive.
        """
        terms = sorted(_topic_tokens(query))
        if not terms:
            return []
        where = ["d.owner_id IS NOT NULL"]
        # Terms are lowercased ``[a-z0-9]+`` tokens by construction, so they
        # carry no tsquery operators; they are still bound as a parameter
        # rather than interpolated.
        params: dict[str, Any] = {"tsquery": " | ".join(terms), "limit": limit}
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
                    to_tsquery('english', :tsquery)
                ) AS score
            FROM chunks c
            JOIN documents d ON d.id = c.document_id
            WHERE {" AND ".join(where)}
              AND to_tsvector('english', c.text) @@ to_tsquery('english', :tsquery)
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
        # Only vectors produced by the *active* model are comparable to this
        # query vector. Without this filter, switching EMBEDDING_PROVIDER (or
        # adding an OPENAI_API_KEY, which flips `auto` from hashing to OpenAI)
        # silently scores new query vectors against stale ones from the old
        # model. Scoped this way the mismatch surfaces as no results plus the
        # warning below, which names the fix.
        where = ["d.owner_id IS NOT NULL", "e.model = :embedding_model"]
        params: dict[str, Any] = {
            "query_vector": json.dumps(query_vector, separators=(",", ":")),
            "limit": limit,
            "embedding_model": self.embedding_service.model,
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
        if not rows:
            await self._warn_on_stale_embedding_model()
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

    async def _search_lodestone(
        self,
        query_vector: list[float],
        owner_id: uuid.UUID | None,
        limit: int,
    ) -> list[UnifiedSearchResult]:
        """The vector arm via Lodestone, with ``_search_postgres``'s filters."""
        model = self.embedding_service.model

        def accept(embedding: Embedding, chunk: Chunk, document: Document) -> bool:
            if document.owner_id is None or embedding.model != model:
                return False
            return owner_id is None or document.owner_id == owner_id

        assert self.lodestone is not None
        found = await lodestone_search(
            self.db, self.lodestone, query_vector, limit=limit, accept=accept
        )
        if not found:
            await self._warn_on_stale_embedding_model()
        return [
            UnifiedSearchResult(
                source="document",
                content=c.chunk.text,
                vector_score=c.score,
                keyword_score=0.0,
                hybrid_score=c.score,
                metadata={
                    **(c.document.doc_metadata or {}),
                    **(c.chunk.chunk_metadata or {}),
                    "document_id": str(c.document.id),
                },
                source_id=c.chunk.id,
                document_title=c.document.filename,
            )
            for c in found
        ]

    async def _warn_on_stale_embedding_model(self) -> None:
        """Say so when the corpus is embedded with a model we are not using.

        The vector arm returning nothing is indistinguishable from an empty
        corpus at the call site, and the two need very different responses.
        """
        rows = (
            (
                await self.db.execute(
                    text("SELECT model, count(*) AS n FROM embeddings GROUP BY model")
                )
            )
            .mappings()
            .all()
        )
        stale = {
            row["model"]: row["n"] for row in rows if row["model"] != self.embedding_service.model
        }
        if stale:
            logger.warning(
                "embedding_model_mismatch",
                active_model=self.embedding_service.model,
                stored_models=stale,
                effect="vector search skipped these rows; keyword search still applies",
                fix="run: python scripts/reindex_embeddings.py",
            )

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
# Document context block
# ---------------------------------------------------------------------------


class DocumentContextBuilder:
    """Builds an LLM-ready context block from document chunks.

    Sections::

        ### Document Context (from ingested documents)
        From <filename>:
          - ...
    """

    _HEADER_DOCUMENTS = "### Document Context (from ingested documents)"
    _DOCUMENTS_SECTION = "From {filename}:"

    def __init__(self, *, token_budget: int | None = None) -> None:
        settings = get_settings()
        self.token_budget = (
            token_budget if token_budget is not None else settings.rag_context_token_budget
        )

    def build(self, chunks: list[UnifiedSearchResult]) -> str:
        return self.build_with_evidence(chunks)[0]

    def build_with_evidence(
        self, chunks: list[UnifiedSearchResult]
    ) -> tuple[str, list[UnifiedSearchResult]]:
        """Render the context and return exactly the document excerpts that fit."""
        admitted: list[UnifiedSearchResult] = []
        block = self._build_document_block(chunks, self.token_budget * _CHARS_PER_TOKEN, admitted)
        return block, admitted

    def _build_document_block(
        self,
        chunks: list[UnifiedSearchResult],
        budget_chars: int,
        admitted: list[UnifiedSearchResult],
    ) -> str:
        if not chunks:
            return ""

        sections: dict[str, list[str]] = {}
        used = len(self._HEADER_DOCUMENTS) + 1

        # Chunks arrive best-first, so spending the budget greedily from the
        # top is the right priority order.
        for chunk in chunks:
            filename = chunk.document_title or "document"
            section = self._DOCUMENTS_SECTION.format(filename=filename)
            if section not in sections:
                sections[section] = []
            # "  - " prefix plus the trailing newline, and the section heading
            # when this is the first chunk quoted from that file.
            overhead = len(_DOCUMENT_LINE_PREFIX) + 1
            if not sections[section]:
                overhead += len(section) + 1
            room = budget_chars - used - overhead
            if room <= 0:
                break

            # No fixed per-chunk cap. Chunks are ~1000 characters and slicing
            # every one to 200 cut off the answer far more often than not, and
            # cut mid-word ("Computer Science Engineering s"). What remains of
            # the budget is the only bound, and a chunk too big for it is
            # trimmed at a word boundary rather than dropped — a prefix of the
            # best-matching evidence beats no evidence at all.
            body = chunk.content.strip()
            if len(body) > room:
                body = _truncate_at_word_boundary(body, room)
            if not body:
                break

            admitted.append(replace(chunk, content=body))
            sections[section].append(f"{_DOCUMENT_LINE_PREFIX}{body}")
            used += len(body) + overhead
            if used >= budget_chars:
                break

        parts: list[str] = [self._HEADER_DOCUMENTS]
        for title, lines in sections.items():
            if lines:
                parts.append(title)
                parts.extend(lines)
        if len(parts) == 1:
            return ""
        return "\n".join(parts)


# ---------------------------------------------------------------------------
# Top-level orchestrator
# ---------------------------------------------------------------------------


class ContextRetriever:
    """Query rewriting → document retrieval → compression → context block."""

    def __init__(
        self,
        db: AsyncSession,
        embedding_service: EmbeddingService | None = None,
        llm_caller: Callable[[str], Coroutine[Any, Any, str]] | None = None,
    ) -> None:
        self.db = db
        self.embedding_service = embedding_service or EmbeddingService()
        self.chunk_retriever = DocumentChunkRetriever(db, self.embedding_service)
        self.builder = DocumentContextBuilder()
        self.query_rewriter = QueryRewriter(llm_caller)
        self.compressor = ContextCompressor(
            token_budget=get_settings().rag_compression_token_budget
        )
        self.reasoner = MultiDocumentReasoner()

    async def retrieve(
        self,
        query: str,
        user_id: uuid.UUID | None,
        *,
        chunk_top_k: int = 5,
        history: list[dict[str, str]] | None = None,
    ) -> RetrievalResult:
        """Retrieve the user's relevant document chunks and render the context."""
        # Uses only the real conversation history supplied by the caller.
        queries = await self.query_rewriter.rewrite(query, history) or [query]
        search_query = " ".join(queries)
        route = route_query_sources(query)

        best: dict[uuid.UUID | None, UnifiedSearchResult] = {}
        for wording in queries:
            for found in await self.chunk_retriever.search(
                query=wording, owner_id=user_id, top_k=chunk_top_k * 3
            ):
                known = best.get(found.source_id)
                if known is None or found.hybrid_score > known.hybrid_score:
                    best[found.source_id] = found
        chunks = sorted(best.values(), key=lambda c: c.hybrid_score, reverse=True)
        chunks = chunks[: chunk_top_k * 3]
        chunk_dicts = [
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
            for c in chunks
        ]
        compressed_chunks = [
            UnifiedSearchResult(
                source=compressed["source"],
                content=compressed["content"],
                vector_score=compressed["vector_score"],
                keyword_score=compressed["keyword_score"],
                hybrid_score=compressed["hybrid_score"],
                metadata=compressed["metadata"],
                source_id=compressed["source_id"],
                document_title=compressed["document_title"],
            )
            for compressed in self.compressor.compress_chunks(search_query, chunk_dicts)
        ]

        context, evidence = self.builder.build_with_evidence(compressed_chunks)
        reasoning_instructions = self.reasoner.reason(search_query, evidence)
        if reasoning_instructions:
            context = f"{reasoning_instructions}\n\n{context}"

        return RetrievalResult(
            query=query,
            chunks=evidence,
            context=context,
            chunk_count=len(evidence),
            route=route,
        )


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------


# Response-hygiene rules shared by every grounded prompt: internal context
# machinery must never surface in the user-facing answer.
_HYGIENE_RULES = (
    "Response rules:\n"
    "- Never mention or quote the context sections, their headings, or labels "
    'such as "Document Context", "chunks", or "retrieved context".\n'
    '- Never describe your own process (no "synthesizing", "based on the '
    'provided context", or similar).\n'
    "- Cite only real uploaded document filenames; never invent source names. "
    "If no document was used, do not add a Source line at all.\n"
    "- Write only the final answer, in a natural tone."
)

# Each sentence of the answer is checked against the sources on its own, and a
# sentence that merges two documents is confirmed by neither.
_SENTENCE_RULE = (
    "Put one fact in each sentence. When documents disagree, write one sentence "
    "for each document that says what that document states."
)

_CITATION_RULE = (
    "When any part of your answer comes from the uploaded document text above, "
    'cite it at the end as "Source: <filename>" (one line per document used).\n'
    f"{_SENTENCE_RULE}"
)

_GROUNDING_RULES = (
    "Grounding rules (mandatory):\n"
    "- Answer ONLY with information present in the context above.\n"
    "- Do not guess, infer, or add anything that is not explicitly there — "
    "no invented skills, projects, names, dates, or numbers.\n"
    "- If the answer is not present in the context above, reply exactly: "
    '"I cannot find that information in the uploaded sources."\n'
    f"- {_SENTENCE_RULE}\n"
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
            "No documents were retrieved for this query, and none "
            "are needed - answer from your own general knowledge.\n\n"
            "Do not cite any source, and do not add a Source line: nothing was "
            "used. Do not refer to the user's uploaded documents at all.\n\n"
            f"{_HYGIENE_RULES}\n\nCurrent User Query:\n{user_query}"
        )

    rules = [_HYGIENE_RULES]
    if route == "documents":
        rules.insert(0, _GROUNDING_RULES)
    else:
        lead = (
            "Use the context above only when it is relevant to the request. "
            "Do not state anything about the user's documents that is not in "
            "the context."
        )
        # Routing is keyword-based, so plenty of genuine document questions
        # ("which university did the candidate attend?") land on "both". They
        # still get document text in the context — and previously nothing told
        # the model to attribute it, which is why answers came back sourceless.
        # Citation follows the evidence, not the router's guess.
        if DocumentContextBuilder._HEADER_DOCUMENTS in context:
            lead = f"{lead}\n{_CITATION_RULE}"
        rules.insert(0, lead)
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


# Words that name the *container* the answer lives in rather than the subject
# being asked about, plus the generic verbs a question is phrased with. Both
# are topical by the stopword test — "resume" and "list" are not filler — but
# neither can ever appear in the passage that answers the question, so counting
# them in the denominator only dilutes real matches.
#
# Measured: "What programming languages does the resume list?" scored 1/4 =
# 0.25 against the chunk reading "Languages: Python, Kotlin, TypeScript, C++",
# landing just under the 0.28 floor. Scoring on {programming, languages}
# instead gives 0.5 and the right chunk is retrieved.
_RETRIEVAL_META_TERMS = frozenset(
    [
        "attachment",
        "attachments",
        "attached",
        "cv",
        "cvs",
        "doc",
        "docs",
        "document",
        "documents",
        "file",
        "files",
        "pdf",
        "pdfs",
        "resume",
        "resumes",
        "upload",
        "uploaded",
        "uploads",
    ]
)

_ASK_VERBS = frozenset(
    [
        "according",
        "contain",
        "containing",
        "contains",
        "describe",
        "described",
        "describes",
        "explain",
        "find",
        "give",
        "include",
        "includes",
        "including",
        "list",
        "listed",
        "lists",
        "mention",
        "mentioned",
        "mentions",
        "provide",
        "said",
        "say",
        "says",
        "search",
        "show",
        "summarise",
        "summarised",
        "summarize",
        "summarized",
        "summarizes",
        "tell",
        "tells",
        "told",
    ]
)

# Below this length a prefix match is more likely to be a coincidence than a
# recovered word boundary, so exact matching applies.
_PREFIX_MATCH_MIN_LEN = 5


def _tokenize(text: str) -> set[str]:
    """All word tokens, stopwords included. Used where raw terms matter."""
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _content_tokens(text: str) -> set[str]:
    """Topical tokens only — stopwords and bare digits removed.

    Relevance decisions use this rather than :func:`_tokenize`, so that
    matching on filler words cannot masquerade as subject-matter overlap.
    """
    return {t for t in _tokenize(text) if t not in _STOPWORDS and not t.isdigit() and len(t) > 1}


def _topic_tokens(query: str) -> set[str]:
    """Query tokens that could plausibly appear in the answering passage.

    :func:`_content_tokens` minus the words naming the corpus ("resume",
    "pdf") and the words phrasing the request ("list", "summarize"). Falls
    back to the full topical set when stripping would leave nothing — a query
    like "summarize my resume" is *entirely* container and instruction, and an
    empty token set would silently disable the keyword signal for it.
    """
    tokens = _content_tokens(query)
    focused = {t for t in tokens if t not in _RETRIEVAL_META_TERMS and t not in _ASK_VERBS}
    return focused or tokens


def _keyword_overlap(query_tokens: set[str], content: str) -> float:
    """Share of the query's *topical* terms that appear in the content.

    Divides by the query's token count rather than the union, so a short
    query is not penalised for the document being long. Returns 0.0 when the
    query is all stopwords — an honest answer, since such a query expresses no
    topic to match on.

    A query term also counts when a content term *starts* with it. PDF text
    extraction routinely welds a heading to the value that follows it — the
    corpus here contains a literal "LanguagesC, C++, Python", where the token
    is "languagesc" — and an exact-match-only test scores that chunk zero for
    the very word it is built around.
    """
    if not query_tokens:
        return 0.0
    content_terms = _content_tokens(content)
    if not content_terms:
        return 0.0
    matched = 0
    for term in query_tokens:
        if term in content_terms or (
            len(term) >= _PREFIX_MATCH_MIN_LEN
            and any(other.startswith(term) for other in content_terms)
        ):
            matched += 1
    return matched / len(query_tokens)


def _truncate_at_word_boundary(text: str, limit: int) -> str:
    """Trim ``text`` to at most ``limit`` characters without splitting a word.

    Falls back to a hard slice when the first word alone exceeds the limit —
    a partial token still beats an empty context block.
    """
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    clipped = text[:limit]
    boundary = clipped.rfind(" ")
    return clipped[:boundary].rstrip() if boundary > 0 else clipped


def _dedupe_by_content(results: list[UnifiedSearchResult]) -> list[UnifiedSearchResult]:
    """Drop repeats of identical chunk text, keeping the first (best-ranked).

    Re-uploading the same file writes a second set of chunks with identical
    text under new ids, so nothing upstream treats them as duplicates. They
    then occupy several of the few top-k slots and a large share of the
    prompt's character budget while adding no evidence.
    """
    seen: set[str] = set()
    unique: list[UnifiedSearchResult] = []
    for result in results:
        fingerprint = " ".join(result.content.split())
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        unique.append(result)
    return unique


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
