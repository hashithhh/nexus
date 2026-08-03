"""Decompose an agent answer into individually checkable claims.

A "claim" is one assertion the answer makes that could be true or false, kept
with its character span so the UI (and any audit) can point at the exact text
the attribution refers to.

Deliberately deterministic and dependency-free: attribution is a *measurement*
layer, so its unit of measurement must not drift between runs the way an LLM
decomposition would. Non-assertions are dropped — headings, bullets that are
pure labels, questions, the grounded-refusal sentence, and the ``Source:``
citation lines the agents are instructed to append (those cite evidence, they
do not assert anything about the world).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Sentence boundary: terminator + whitespace, before something that starts a
# new sentence. Abbreviations are re-merged afterwards (see _sentence_spans).
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])")
_ABBREVIATIONS = ("e.g.", "i.e.", "etc.", "vs.", "approx.", "Dr.", "Mr.", "Ms.", "Fig.")

_CITATION_LINE = re.compile(r"^\s*sources?\s*:", re.IGNORECASE)
_HEADING = re.compile(r"^\s*(#{1,6}\s|\*\*[^*]+\*\*\s*:?\s*$)")
_LIST_MARKER = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_REFUSAL = "i cannot find that information in the uploaded sources"

# A claim needs some substance: below this it is a fragment ("Yes.", "Done.").
_MIN_CLAIM_CHARS = 12
_MIN_CLAIM_WORDS = 3


@dataclass(frozen=True)
class Claim:
    """One assertion from the answer, with its span in the original text."""

    index: int
    text: str
    char_start: int
    char_end: int


class ClaimDecomposer:
    """Splits an answer into claims, preserving character offsets."""

    def decompose(self, answer: str) -> list[Claim]:
        """Return the checkable claims in ``answer``, in order of appearance."""
        claims: list[Claim] = []
        for start, end in self._candidate_spans(answer):
            raw = answer[start:end]
            stripped = raw.strip()
            if not stripped:
                continue

            # Trim list markers off the front, keeping offsets honest.
            marker = _LIST_MARKER.match(stripped)
            offset = start + (len(raw) - len(raw.lstrip()))
            if marker:
                offset += marker.end()
                stripped = stripped[marker.end() :]

            if not self._is_claim(stripped):
                continue

            claims.append(
                Claim(
                    index=len(claims),
                    text=stripped,
                    char_start=offset,
                    char_end=offset + len(stripped),
                )
            )
        return claims

    def _candidate_spans(self, answer: str) -> list[tuple[int, int]]:
        """Split into line-then-sentence spans, as (start, end) offsets."""
        spans: list[tuple[int, int]] = []
        line_start = 0
        for line in answer.splitlines(keepends=True):
            content = line.rstrip("\r\n")
            if content.strip():
                for rel_start, rel_end in self._sentence_spans(content):
                    spans.append((line_start + rel_start, line_start + rel_end))
            line_start += len(line)
        return spans

    def _sentence_spans(self, line: str) -> list[tuple[int, int]]:
        """Sentence spans within one line, guarding known abbreviations."""
        spans: list[tuple[int, int]] = []
        cursor = 0
        for part in _SENTENCE_SPLIT.split(line):
            if not part:
                continue
            start = line.index(part, cursor)
            end = start + len(part)
            # Merge a split that landed right after an abbreviation.
            if spans and line[: spans[-1][1]].rstrip().endswith(_ABBREVIATIONS):
                spans[-1] = (spans[-1][0], end)
            else:
                spans.append((start, end))
            cursor = end
        return spans

    def _is_claim(self, text: str) -> bool:
        """True when the text asserts something checkable."""
        lowered = text.lower().strip()
        if _CITATION_LINE.match(text) or _HEADING.match(text):
            return False
        if lowered.rstrip(".").strip() == _REFUSAL:
            return False
        if text.rstrip().endswith("?"):
            return False
        if len(lowered) < _MIN_CLAIM_CHARS:
            return False
        return len(re.findall(r"[a-z0-9]+", lowered)) >= _MIN_CLAIM_WORDS
