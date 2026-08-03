from __future__ import annotations

import re
from typing import Any

from app.core.logging import get_logger

logger = get_logger(__name__)

# Words that flip the polarity of a claim. A pair of similar statements where
# exactly one side carries a negation marker is a likely contradiction.
_NEGATION_MARKERS = {
    "not",
    "no",
    "never",
    "none",
    "cannot",
    "can't",
    "won't",
    "don't",
    "doesn't",
    "isn't",
    "aren't",
    "wasn't",
    "weren't",
    "without",
}

# Antonym pairs common in technical/policy text: if similar statements use
# opposite sides of a pair, they conflict.
_ANTONYM_PAIRS = [
    ("allow", "forbid"),
    ("allow", "prohibit"),
    ("allow", "deny"),
    ("allows", "forbids"),
    ("allows", "prohibits"),
    ("allows", "denies"),
    ("allowed", "forbidden"),
    ("allowed", "prohibited"),
    ("allowed", "denied"),
    ("permit", "forbid"),
    ("permits", "forbids"),
    ("permitted", "forbidden"),
    ("enable", "disable"),
    ("enabled", "disabled"),
    ("enables", "disables"),
    ("include", "exclude"),
    ("includes", "excludes"),
    ("included", "excluded"),
    ("increase", "decrease"),
    ("increases", "decreases"),
    ("support", "reject"),
    ("supports", "rejects"),
    ("supported", "unsupported"),
    ("required", "optional"),
    ("require", "forbid"),
    ("requires", "forbids"),
    ("accept", "refuse"),
    ("accepts", "refuses"),
    ("always", "never"),
    ("all", "none"),
    ("secure", "insecure"),
    ("safe", "unsafe"),
    ("valid", "invalid"),
    ("stable", "unstable"),
]

# Tokens too generic to indicate a shared topic on their own.
_STOP_TOKENS = {
    "the",
    "a",
    "an",
    "is",
    "are",
    "was",
    "were",
    "be",
    "been",
    "being",
    "and",
    "or",
    "but",
    "if",
    "then",
    "of",
    "to",
    "in",
    "on",
    "for",
    "with",
    "at",
    "by",
    "from",
    "as",
    "it",
    "its",
    "this",
    "that",
    "these",
    "those",
    "user",
    "users",
    "you",
    "we",
    "they",
    "i",
    "he",
    "she",
    "has",
    "have",
    "had",
    "do",
    "does",
    "did",
    "will",
    "would",
    "can",
    "could",
    "should",
    "may",
    "might",
    "must",
    "per",
    "than",
    "also",
    "not",
    "no",
    "never",
    "none",
}


class MultiDocumentReasoner:
    """Performs cross-document synthesis, identifying conflicts and complementary facts."""

    # Statements must share this much vocabulary to be "about the same thing".
    _TOPIC_OVERLAP_MIN = 0.2
    # Above this they are near-duplicates, not conflicting claims.
    _TOPIC_OVERLAP_MAX = 0.9

    def reason(self, query: str, memories: list[Any], chunks: list[Any]) -> str:
        """Analyzes memories and document chunks for semantic connections.

        Produces a 'Reasoning & Synthesis' block explaining connections, conflicts,
        and citations to guide the LLM's response generation.
        """
        items = self._collect_items(memories, chunks)
        conflicts = self._detect_conflicts(items)
        complements = self._detect_complements(items)

        lines: list[str] = []
        if conflicts or complements:
            lines.append("### Cross-Source Reasoning & Synthesis Instructions")

            if conflicts:
                lines.append("Potential Conflicts Found:")
                for conflict in conflicts:
                    lines.append(f"- [CONFLICT] {conflict}")
                lines.append(
                    "Guidance: Prioritize User Memory over general documents, and newer documents over older ones."
                )

            if complements:
                lines.append("Connected Topics (Complementary Info):")
                for topic, sources in complements.items():
                    source_list = ", ".join(sources)
                    lines.append(
                        f"- Topic '{topic}' is referenced across: {source_list}. Synthesize these facts."
                    )

            if chunks:
                lines.append(
                    "Citation Rule: When details come from a document, cite only its "
                    'filename at the end of the answer ("Source: <filename>"). Details '
                    "that come from what you know about the user are used silently — "
                    "never name, label, or reference the memory system in the answer."
                )
            else:
                lines.append(
                    "Citation Rule: Do not add any Source line — this answer draws "
                    "only on what you know about the user, which is used silently."
                )

        return "\n".join(lines) if lines else ""

    # ------------------------------------------------------------------ helpers

    def _collect_items(
        self, memories: list[Any], chunks: list[Any]
    ) -> list[tuple[str, str, set[str]]]:
        items: list[tuple[str, str, set[str]]] = []
        for m in memories:
            content = m.memory.content
            source = f"User Memory ({m.memory.memory_type})"
            items.append((source, content, self._tokenize(content)))
        for c in chunks:
            content = c.content
            source = c.document_title or "Document Chunk"
            items.append((source, content, self._tokenize(content)))
        return items

    def _detect_conflicts(self, items: list[tuple[str, str, set[str]]]) -> list[str]:
        conflicts: list[str] = []
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                src1, text1, tokens1 = items[i]
                src2, text2, tokens2 = items[j]

                overlap = len(tokens1 & tokens2) / max(len(tokens1 | tokens2), 1)
                if not (self._TOPIC_OVERLAP_MIN <= overlap < self._TOPIC_OVERLAP_MAX):
                    continue

                reason = self._conflict_reason(text1, tokens1, text2, tokens2)
                if reason:
                    conflicts.append(f"'{src1}' and '{src2}': {reason}")
        return conflicts

    def _conflict_reason(
        self, text1: str, tokens1: set[str], text2: str, tokens2: set[str]
    ) -> str | None:
        """Return a human-readable reason if two similar statements disagree."""
        # 1. Opposite polarity: exactly one side is negated.
        neg1 = bool(tokens1 & _NEGATION_MARKERS) or bool(re.search(r"\w+n't\b", text1.lower()))
        neg2 = bool(tokens2 & _NEGATION_MARKERS) or bool(re.search(r"\w+n't\b", text2.lower()))
        if neg1 != neg2:
            return "one statement negates what the other asserts."

        # 2. Antonyms: the statements use opposite sides of an antonym pair.
        for left, right in _ANTONYM_PAIRS:
            if (left in tokens1 and right in tokens2) or (right in tokens1 and left in tokens2):
                return f"opposing terms ('{left}' vs '{right}') about the same topic."

        # 3. Differing numeric values for the same claim.
        nums1 = set(re.findall(r"\b\d+(?:[\.,]\d+)*\b", text1))
        nums2 = set(re.findall(r"\b\d+(?:[\.,]\d+)*\b", text2))
        if nums1 and nums2 and nums1 != nums2:
            return "differing numeric specifications for a similar topic."

        # 4. Differing hex color values.
        hex1 = set(re.findall(r"#[0-9a-fA-F]{3,6}\b", text1))
        hex2 = set(re.findall(r"#[0-9a-fA-F]{3,6}\b", text2))
        if hex1 and hex2 and hex1 != hex2:
            return f"different color values ({sorted(hex1)} vs {sorted(hex2)})."

        return None

    def _detect_complements(self, items: list[tuple[str, str, set[str]]]) -> dict[str, list[str]]:
        """Find content terms shared across distinct sources (no hardcoded topic list)."""
        term_sources: dict[str, set[str]] = {}
        for source, _content, tokens in items:
            for token in tokens:
                if token in _STOP_TOKENS or len(token) < 3 or token.isdigit():
                    continue
                term_sources.setdefault(token, set()).add(source)

        shared = [(term, sources) for term, sources in term_sources.items() if len(sources) > 1]
        # Most widely shared terms first; cap so the block stays small.
        shared.sort(key=lambda pair: (-len(pair[1]), pair[0]))
        return {term.capitalize(): sorted(sources) for term, sources in shared[:5]}

    def _tokenize(self, text: str) -> set[str]:
        return set(re.findall(r"[a-z0-9']+", text.lower()))
