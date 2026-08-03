from __future__ import annotations

import re
from typing import Any, ClassVar

from app.core.logging import get_logger

logger = get_logger(__name__)


class ContextCompressor:
    """Compresses retrieved context to fit token budgets while retaining relevance."""

    _CHARS_PER_TOKEN: ClassVar[int] = 4

    def __init__(self, *, token_budget: int = 500) -> None:
        self.token_budget = token_budget

    def compress_chunks(self, query: str, chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Compresses a list of retrieved chunks/results at sentence level.

        Each chunk is expected to have 'content' or 'text', 'source_id', etc.
        Returns a list of compressed chunks containing only the most relevant sentences.
        """
        query_tokens = self._tokenize(query)
        if not query_tokens or not chunks:
            return chunks

        budget_chars = self.token_budget * self._CHARS_PER_TOKEN

        # Extract sentences from all chunks
        all_sentences: list[dict[str, Any]] = []
        for i, chunk in enumerate(chunks):
            text = chunk.get("content") or chunk.get("text") or ""
            source_id = chunk.get("source_id") or chunk.get("chunk_id") or i
            doc_title = chunk.get("document_title") or chunk.get("filename")

            # Simple sentence splitting
            sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
            for j, sent in enumerate(sentences):
                tokens = self._tokenize(sent)
                score = self._jaccard_overlap(query_tokens, tokens)
                # Boost sentences that match original chunk order slightly to maintain coherence
                position_boost = 0.05 * (1.0 - (j / max(len(sentences), 1)))
                all_sentences.append(
                    {
                        "text": sent,
                        "score": score + position_boost,
                        "source_id": source_id,
                        "doc_title": doc_title,
                        "chunk_index": i,
                        "sentence_index": j,
                        "tokens": tokens,
                        "original_chunk": chunk,
                    }
                )

        # Sort sentences by score descending
        all_sentences.sort(key=lambda s: s["score"], reverse=True)

        # Deduplicate sentences semantically (Jaccard similarity threshold 0.7)
        unique_sentences: list[dict[str, Any]] = []
        for sent in all_sentences:
            is_dup = False
            for existing in unique_sentences:
                if self._jaccard_overlap(sent["tokens"], existing["tokens"]) >= 0.7:
                    is_dup = True
                    break
            if not is_dup:
                unique_sentences.append(sent)

        # Re-group the selected sentences by original chunk to keep coherence
        # Sort them by chunk_index then sentence_index to maintain reading order
        admitted_sentences: list[dict[str, Any]] = []
        used_chars = 0

        # Select sentences until budget is reached
        for sent in unique_sentences:
            cost = len(sent["text"]) + 2  # account for space/newlines
            # Always admit the first sentence, even if it alone blows the
            # budget — an empty context is worse than a slightly oversized one.
            if used_chars + cost > budget_chars and admitted_sentences:
                break
            admitted_sentences.append(sent)
            used_chars += cost
            if used_chars >= budget_chars:
                break

        # Re-order admitted sentences by original chunk and sentence index
        admitted_sentences.sort(key=lambda s: (s["chunk_index"], s["sentence_index"]))

        # Build reconstructed chunks
        reconstructed_chunks: dict[Any, dict[str, Any]] = {}
        for sent in admitted_sentences:
            orig_chunk = sent["original_chunk"]
            cid = sent["source_id"]
            if cid not in reconstructed_chunks:
                reconstructed_chunks[cid] = {
                    **orig_chunk,
                    "content": sent["text"],
                    "original_content": orig_chunk.get("content") or orig_chunk.get("text"),
                }
            else:
                reconstructed_chunks[cid]["content"] += " " + sent["text"]

        return list(reconstructed_chunks.values())

    def _tokenize(self, text: str) -> set[str]:
        return set(re.findall(r"[a-z0-9]+", text.lower()))

    def _jaccard_overlap(self, left: set[str], right: set[str]) -> float:
        if not left or not right:
            return 0.0
        intersection = left & right
        return len(intersection) / len(left | right)
