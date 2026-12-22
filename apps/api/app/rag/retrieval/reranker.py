"""Rerankers for the retrieval pipeline.

* ``OnnxReranker`` scores (query, chunk) pairs with the pinned local MiniLM
  cross-encoder. Enabled by ``settings.rag_reranker_enabled``.
* :class:`LexicalReranker` needs no model: term coverage plus a bigram-order
  bonus. It is the default.

``get_reranker()`` picks one from settings and caches it for the process.
"""

from __future__ import annotations

import re
from itertools import pairwise
from pathlib import Path
from threading import Lock
from typing import Protocol

from app.core.config import get_settings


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


_cached_reranker: Reranker | None = None


_load_lock = Lock()


def get_reranker() -> Reranker:
    with _load_lock:
        return _load()


def _load() -> Reranker:
    """Reranker from settings."""
    global _cached_reranker
    if _cached_reranker is not None:
        return _cached_reranker

    settings = get_settings()
    if settings.rag_reranker_enabled:
        from app.rag.retrieval.onnx_ranker import OnnxReranker

        _cached_reranker = OnnxReranker(Path(settings.minilm_dir).expanduser() / "ranker")
    else:
        _cached_reranker = LexicalReranker()
    return _cached_reranker


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _bigrams(tokens: list[str]) -> set[tuple[str, str]]:
    return set(pairwise(tokens))
