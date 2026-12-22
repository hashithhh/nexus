"""Rerankers for the retrieval pipeline.

Three implementations behind one interface:

* OnnxReranker uses the pinned local MiniLM cross-encoder.
* :class:`CrossEncoderReranker` — scores (query, chunk) pairs with a cross
  encoder (``BAAI/bge-reranker-large`` by default). Requires the optional
  ``sentence-transformers`` package and is enabled via
  ``settings.rag_reranker_enabled``.
* :class:`LexicalReranker` — dependency-free fallback: term coverage +
  bigram-order bonus. Used whenever the cross encoder is disabled or its
  import/model load fails, so retrieval never hard-depends on torch.

``get_reranker()`` picks the right one from settings and caches it (the cross
encoder loads a large model — it must be created once per process).
"""

from __future__ import annotations

import re
from itertools import pairwise
from pathlib import Path
from threading import Lock
from typing import Protocol

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class Reranker(Protocol):
    def score(self, query: str, texts: list[str]) -> list[float]:
        """Return one relevance score per text, higher is more relevant."""
        ...


class LexicalReranker:
    """Query-term coverage with a phrase-order bonus. Scores in [0, 1]."""

    def score(self, query: str, texts: list[str]) -> list[float]:
        query_terms = _tokens(query)
        if not query_terms:
            return [0.0] * len(texts)
        query_bigrams = _bigrams(query_terms)
        scores: list[float] = []
        for text in texts:
            text_terms = _tokens(text)
            if not text_terms:
                scores.append(0.0)
                continue
            coverage = len(set(query_terms) & set(text_terms)) / len(set(query_terms))
            order_bonus = 0.0
            if query_bigrams:
                text_bigrams = _bigrams(text_terms)
                order_bonus = len(query_bigrams & text_bigrams) / len(query_bigrams)
            scores.append(0.75 * coverage + 0.25 * order_bonus)
        return scores


class CrossEncoderReranker:
    """sentence-transformers CrossEncoder wrapper (optional dependency)."""

    def __init__(self, model_name: str) -> None:
        from sentence_transformers import CrossEncoder  # deferred heavy import

        self._model = CrossEncoder(model_name)

    def score(self, query: str, texts: list[str]) -> list[float]:
        if not texts:
            return []
        raw = self._model.predict([(query, text) for text in texts])
        return [float(s) for s in raw]


_cached_reranker: Reranker | None = None


_load_lock = Lock()


def get_reranker() -> Reranker:
    with _load_lock:
        return _load()


def _load() -> Reranker:
    """Reranker from settings; cross encoder when enabled and importable."""
    global _cached_reranker
    if _cached_reranker is not None:
        return _cached_reranker

    settings = get_settings()
    if settings.rag_reranker_enabled and settings.rag_reranker_model == "minilm-onnx":
        from app.rag.retrieval.onnx_ranker import OnnxReranker

        _cached_reranker = OnnxReranker(Path(settings.minilm_dir).expanduser() / "ranker")
        return _cached_reranker
    if settings.rag_reranker_enabled:
        try:
            _cached_reranker = CrossEncoderReranker(settings.rag_reranker_model)
            logger.info("reranker_loaded", model=settings.rag_reranker_model)
            return _cached_reranker
        except Exception as e:  # missing package, download failure, OOM …
            logger.warning("reranker_unavailable_falling_back", error=str(e))

    _cached_reranker = LexicalReranker()
    return _cached_reranker


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _bigrams(tokens: list[str]) -> set[tuple[str, str]]:
    return set(pairwise(tokens))
