"""Causal attribution: which retrieved chunks actually caused which claims.

Similarity alone answers "which chunk *looks* related to this sentence" — a
chunk can score high simply by sharing vocabulary with the query while
contributing nothing the answer relied on. This engine measures contribution
instead, with a leave-one-out counterfactual over the retrieved set:

    support(S)        groundedness of the claim given chunk set S
    necessity(i)      support(S) - support(S \\ {i})   -> what is lost without i
    sufficiency(i)    support({i})                    -> what i provides alone
    causal_score(i)   blend of the two

Necessity is the causal signal: a chunk whose content is duplicated elsewhere
in the retrieved set scores near zero however similar it looks, because the
claim survives its removal. Sufficiency keeps genuinely-redundant-but-real
evidence from being erased entirely.

That says where a claim came from, not whether it is true to its source. The
verdict is a separate question, answered by :mod:`app.attribution.entailment`
when its model is installed and by ``support`` against a threshold otherwise.

``support`` blends IDF-weighted term coverage (IDF computed over the retrieved
set, so boilerplate shared by every chunk carries little weight) with the
maximum embedding similarity in the set. Both are deterministic, so a run can
be re-measured and reproduce its numbers.

Runs off the request path — see :mod:`app.attribution.scheduler`.
"""

from __future__ import annotations

import asyncio
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.attribution.claims import Claim, ClaimDecomposer
from app.attribution.entailment import Judgement, get_entailment_model
from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.attribution import (
    AttributionClaim,
    AttributionEdge,
    AttributionRetrieval,
    AttributionRun,
)
from app.rag.embeddings.service import EmbeddingService

logger = get_logger(__name__)

# support() blend: lexical coverage carries most of the weight because it is
# what actually shows a claim's specifics (numbers, names) came from a chunk;
# embedding similarity catches paraphrase the term overlap misses.
_COVERAGE_WEIGHT = 0.7
_SEMANTIC_WEIGHT = 0.3

# causal_score blend. Necessity leads — it is the counterfactual — while
# sufficiency keeps duplicated-but-real evidence visible.
_NECESSITY_WEIGHT = 0.6
_SUFFICIENCY_WEIGHT = 0.4

_STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "he",
        "her",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "me",
        "my",
        "not",
        "of",
        "on",
        "or",
        "our",
        "she",
        "should",
        "so",
        "some",
        "such",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "to",
        "too",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
    ]
)


@dataclass(frozen=True)
class ChunkContribution:
    """One chunk's measured contribution to one claim."""

    retrieval_id: object
    necessity: float
    sufficiency: float
    causal_score: float


@dataclass
class ScoredClaim:
    """A claim with its support and per-chunk causal contributions."""

    claim: Claim
    support: float
    judgement: Judgement
    checked_by: Literal["entailment", "lexical"] = "lexical"
    contributions: list[ChunkContribution] = field(default_factory=list)

    @property
    def supported(self) -> bool:
        return self.judgement.verdict == "supported"


class CausalScorer:
    """Pure scoring over a fixed candidate set — no DB, fully deterministic."""

    def __init__(self, chunk_texts: list[str]) -> None:
        self._chunk_terms = [self._terms(text) for text in chunk_texts]
        self._default_idf = 1.0
        self._idf = self._build_idf(self._chunk_terms)

    def support(
        self, claim_terms: set[str], indices: list[int], similarities: list[float]
    ) -> float:
        """Groundedness of a claim given the chunk subset ``indices``."""
        if not indices:
            return 0.0
        coverage = self._coverage(claim_terms, indices)
        semantic = max((similarities[i] for i in indices), default=0.0)
        blended = _COVERAGE_WEIGHT * coverage + _SEMANTIC_WEIGHT * max(semantic, 0.0)
        return blended * self.numbers_found(claim_terms, indices)

    def numbers_found(self, claim_terms: set[str], indices: list[int] | None = None) -> float:
        """Share of the claim's numbers that appear in the subset.

        A number is the fact a reader is most likely to act on and the one a
        model most often gets wrong, yet as one term among many it carries
        little coverage weight, so "efficiency was 31 percent" would score
        almost as well as the source's "24 percent". Requiring each number to
        appear scales support down for every figure the chunks do not contain.
        """
        numbers = {
            term
            for term in claim_terms
            if not term.startswith("@") and any(ch.isdigit() for ch in term)
        }
        if not numbers:
            return 1.0
        if indices is None:
            indices = list(range(len(self._chunk_terms)))
        vocabulary: set[str] = set()
        for i in indices:
            vocabulary |= self._chunk_terms[i]
        matched = numbers & vocabulary
        bindings = {term.split(":", 1)[0] for term in vocabulary if term.startswith("@")}
        for term in claim_terms:
            if term.startswith("@") and term not in vocabulary:
                unit, number = term.split(":", 1)
                if unit in bindings:
                    matched.discard(number)
        return len(matched) / len(numbers)

    def contributions(
        self, claim_terms: set[str], similarities: list[float]
    ) -> tuple[float, list[tuple[float, float, float]]]:
        """Full support plus (necessity, sufficiency, causal) per chunk."""
        all_indices = list(range(len(self._chunk_terms)))
        full = self.support(claim_terms, all_indices, similarities)

        scored: list[tuple[float, float, float]] = []
        for i in all_indices:
            without = [j for j in all_indices if j != i]
            necessity = max(full - self.support(claim_terms, without, similarities), 0.0)
            sufficiency = self.support(claim_terms, [i], similarities)
            causal = _NECESSITY_WEIGHT * necessity + _SUFFICIENCY_WEIGHT * sufficiency
            scored.append((necessity, sufficiency, causal))
        return full, scored

    def _coverage(self, claim_terms: set[str], indices: list[int]) -> float:
        """Share of the claim's IDF mass covered by the subset's vocabulary."""
        if not claim_terms:
            return 0.0
        total = sum(self._idf.get(term, self._default_idf) for term in claim_terms)
        if total == 0:
            return 0.0
        covered_vocab: set[str] = set()
        for i in indices:
            covered_vocab |= self._chunk_terms[i]
        covered = sum(
            self._idf.get(term, self._default_idf) for term in claim_terms if term in covered_vocab
        )
        return covered / total

    def _build_idf(self, chunk_terms: list[set[str]]) -> dict[str, float]:
        """IDF over the retrieved set: terms in every chunk discriminate nothing."""
        n = len(chunk_terms)
        self._default_idf = math.log(1 + n) if n else 1.0
        idf: dict[str, float] = {}
        vocabulary: set[str] = set()
        for terms in chunk_terms:
            vocabulary |= terms
        for term in vocabulary:
            df = sum(1 for terms in chunk_terms if term in terms)
            idf[term] = math.log(1 + (n / df)) if df else self._default_idf
        return idf

    @staticmethod
    def _terms(text: str) -> set[str]:
        # Keep signed decimal quantities intact, including single digits. A
        # bracketed citation index is metadata, not part of the assertion.
        text = re.sub(r"\[\d+(?:\s*,\s*\d+)*\]", " ", text.lower())
        tokens = re.findall(
            r"(?<!\w)[+\u2212-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)"
            r"|[a-z0-9]+|%|[;.!?]",
            text,
        )
        terms: set[str] = set()
        for i, token in enumerate(tokens):
            if token[-1].isdigit() and not token[0].isalpha():
                number = token.replace(",", "").replace("\u2212", "-").lstrip("+")
                # Normalize exactly, without rounding long decimals through a float.
                sign = "-" if number.startswith("-") else ""
                whole, _, fraction = number.removeprefix("-").partition(".")
                number = sign + (whole.lstrip("0") or "0")
                fraction = fraction.rstrip("0")
                if fraction:
                    number += "." + fraction
                terms.add(number)
                # Keep the local quantity-to-unit association. Only compare
                # bindings when the evidence actually names the same unit.
                if i + 1 < len(tokens):
                    unit = tokens[i + 1]
                    if unit == "%":
                        unit = "percent"
                    if unit.isalpha() and len(unit) > 1 and unit not in _STOPWORDS:
                        terms.add(f"@{unit}:{number}")
            elif len(token) > 1 and token not in _STOPWORDS:
                terms.add(token)
        return terms


class CausalAttributionEngine:
    """Measures and persists claim -> chunk causal links for one run."""

    def __init__(self, db: AsyncSession, embedding_service: EmbeddingService | None = None) -> None:
        self.db = db
        self.embedding_service = embedding_service or EmbeddingService()
        self.decomposer = ClaimDecomposer()

    async def analyze(self, run: AttributionRun) -> list[ScoredClaim]:
        """Decompose the answer, measure causality, persist claims and edges."""
        retrievals = (
            (
                await self.db.execute(
                    select(AttributionRetrieval)
                    .where(AttributionRetrieval.run_id == run.id)
                    .order_by(AttributionRetrieval.rank)
                )
            )
            .scalars()
            .all()
        )

        scored = await self.score(run.answer, list(retrievals))
        await self.persist(run, scored, list(retrievals))
        return scored

    async def score(self, answer: str, retrievals: list[AttributionRetrieval]) -> list[ScoredClaim]:
        """Score detached inputs without holding a database connection."""
        settings = get_settings()
        claims = self.decomposer.decompose(answer)
        model = get_entailment_model() if claims and retrievals else None
        scored_claims: list[ScoredClaim] = []

        if claims and retrievals:
            scorer = CausalScorer([r.content for r in retrievals])
            names = [_document_name(r) for r in retrievals]
            # A number may be in the title only: "the 2026 report".
            named = (
                CausalScorer([f"{n} {r.content}" for n, r in zip(names, retrievals, strict=True)])
                if model
                else scorer
            )
            chunk_vectors = await self.embedding_service.embed_documents(
                [r.content for r in retrievals]
            )
            vectors = await self.embedding_service.embed_queries([claim.text for claim in claims])
            for claim, claim_vector in zip(claims, vectors, strict=True):
                similarities = [_cosine(claim_vector, v) for v in chunk_vectors]
                claim_terms = CausalScorer._terms(claim.text)
                support, per_chunk = scorer.contributions(claim_terms, similarities)

                contributions = [
                    ChunkContribution(
                        retrieval_id=retrievals[i].id,
                        necessity=necessity,
                        sufficiency=sufficiency,
                        causal_score=causal,
                    )
                    for i, (necessity, sufficiency, causal) in enumerate(per_chunk)
                    if causal >= settings.attribution_edge_min_causal_score
                ]
                contributions.sort(key=lambda c: c.causal_score, reverse=True)
                # One wrong figure makes the claim wrong, however much of the
                # rest matches, so every number must appear in the passages.
                numbers_ok = named.numbers_found(claim_terms) == 1.0
                if model is None:
                    judgement = Judgement(
                        "supported"
                        if support >= settings.attribution_support_threshold and numbers_ok
                        else "not_found",
                        support,
                    )
                else:
                    judgement = await asyncio.to_thread(
                        model.judge,
                        claim.text,
                        [r.content for r in retrievals],
                        partial(_overlap, claim_terms),
                        names,
                    )
                    if judgement.verdict == "supported" and not numbers_ok:
                        judgement = Judgement("not_found", 0.0)
                scored_claims.append(
                    ScoredClaim(
                        claim=claim,
                        support=support,
                        judgement=judgement,
                        checked_by="lexical" if model is None else "entailment",
                        contributions=contributions,
                    )
                )
        else:
            scored_claims = [
                ScoredClaim(claim=claim, support=0.0, judgement=Judgement("not_found", 0.0))
                for claim in claims
            ]

        return scored_claims

    async def persist(
        self,
        run: AttributionRun,
        scored_claims: list[ScoredClaim],
        retrievals: list[AttributionRetrieval],
    ) -> None:
        """Store the claims. ``retrievals`` is the list they were scored against."""
        for scored in scored_claims:
            judgement = scored.judgement
            row = AttributionClaim(
                run_id=run.id,
                claim_index=scored.claim.index,
                text=scored.claim.text,
                char_start=scored.claim.char_start,
                char_end=scored.claim.char_end,
                support_score=scored.support,
                supported=scored.supported,
                verdict=judgement.verdict,
                checked_by=scored.checked_by,
                confidence=judgement.confidence,
                evidence=judgement.evidence,
                evidence_retrieval_id=None
                if judgement.passage is None
                else retrievals[judgement.passage].id,
            )
            self.db.add(row)
            await self.db.flush()
            for rank, contribution in enumerate(scored.contributions):
                self.db.add(
                    AttributionEdge(
                        claim_id=row.id,
                        retrieval_id=contribution.retrieval_id,
                        rank=rank,
                        causal_score=contribution.causal_score,
                        necessity=contribution.necessity,
                        sufficiency=contribution.sufficiency,
                    )
                )

        run.status = "completed"
        run.completed_at = datetime.now(UTC)
        await self.db.flush()

        logger.info(
            "attribution_analysis_complete",
            run_id=str(run.id),
            claims=len(scored_claims),
            unsupported=sum(1 for s in scored_claims if not s.supported),
            contradicted=sum(1 for s in scored_claims if s.judgement.verdict == "contradicted"),
        )


def _document_name(retrieval: AttributionRetrieval) -> str:
    """File name in words, then title. People use either: the word "brochure"
    may be in the file name only, and "scan-0412.pdf" says nothing."""
    file = re.sub(r"[-_]+", " ", (retrieval.document_title or "").rsplit(".", 1)[0])
    heading = retrieval.heading or ""
    if set(file.lower().split()) <= set(re.findall(r"\w+", heading.lower())):
        return heading
    return f"{file}, {heading}" if heading else file


def _overlap(claim_terms: set[str], text: str) -> float:
    """Share of the claim's words and numbers that appear in ``text``."""
    plain = {term for term in claim_terms if not term.startswith("@")}
    return len(plain & CausalScorer._terms(text)) / len(plain) if plain else 0.0


def _cosine(left: list[float], right: list[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right, strict=False))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot / (left_norm * right_norm)
