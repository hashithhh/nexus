"""Recursive text chunker with metadata retention.

Structure-aware: input is first split at section boundaries (markdown
headings and ALL-CAPS heading lines, as PDF extraction produces for resume
sections like ``SKILLS`` / ``EXPERIENCE``), so a chunk never spans two
sections and every chunk carries its section title in metadata. Within a
section, splitting prefers paragraph and line boundaries, which keeps
bullet-list items intact.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

# A new section starts at a markdown heading or a short ALL-CAPS line.
_SECTION_BOUNDARY = re.compile(r"\n(?=#{1,6}\s)|\n(?=[A-Z][A-Z0-9 \t&/\-]{2,59}(?:\n|$))")
_MARKDOWN_HEADING = re.compile(r"^#{1,6}\s+\S")


@dataclass(frozen=True)
class TextChunk:
    text: str
    index: int
    start_char: int
    end_char: int
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def token_count(self) -> int:
        return len(self.text.split())


class RecursiveTextChunker:
    """Split text by progressively smaller separators while preserving overlap."""

    def __init__(self, chunk_size: int = 1000, chunk_overlap: int = 200) -> None:
        if chunk_size < 100:
            raise ValueError("chunk_size must be at least 100 characters")
        if chunk_overlap < 0 or chunk_overlap >= chunk_size:
            raise ValueError("chunk_overlap must be non-negative and smaller than chunk_size")
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.separators = ["\n\n", "\n", ". ", " ", ""]

    def chunk(
        self,
        text: str,
        metadata: dict[str, Any] | None = None,
        *,
        page_starts: Sequence[tuple[int, int]] = (),
    ) -> list[TextChunk]:
        """Split ``text``. ``page_starts`` are (page number, offset in text) pairs."""
        lead = len(text) - len(text.lstrip())
        clean_text = text.strip()
        if not clean_text:
            return []
        pages = [number for number, _ in page_starts]
        offsets = [offset - lead for _, offset in page_starts]
        chunks: list[TextChunk] = []

        def add(start: int, end: int, section_meta: dict[str, Any]) -> None:
            raw = clean_text[start:end]
            body = raw.strip()
            if not body:
                return
            start += len(raw) - len(raw.lstrip())
            end = start + len(body)
            meta = {**section_meta, "chunk_index": len(chunks)}
            if pages:
                meta["page_start"] = pages[max(bisect_right(offsets, start) - 1, 0)]
                meta["page_end"] = pages[max(bisect_right(offsets, end - 1) - 1, 0)]
            chunks.append(TextChunk(body, len(chunks), start, end, meta))

        # Pieces are contiguous, so a chunk is always clean_text[start:end].
        # Searching for its text instead would misplace repeated passages.
        for start, section_end in self._section_spans(clean_text):
            section = clean_text[start:section_end]
            section_meta = dict(metadata or {})
            header = self._section_header(section)
            if header:
                section_meta["section"] = header
            end = start
            for piece in self._split_recursive(section, self.separators):
                piece_end = end + len(piece)
                if end > start and piece_end - start > self.chunk_size:
                    add(start, end, section_meta)
                    start = self._overlap_start(clean_text, start, end)
                end = piece_end
                while end - start > self.chunk_size:
                    cut = start + self.chunk_size
                    add(start, cut, section_meta)
                    start = self._overlap_start(clean_text, start, cut)
            add(start, end, section_meta)
        return chunks

    def _section_spans(self, text: str) -> list[tuple[int, int]]:
        """Section boundaries, so chunks never straddle two sections."""
        spans: list[tuple[int, int]] = []
        start = 0
        for boundary in _SECTION_BOUNDARY.finditer(text):
            spans.append((start, boundary.start()))
            start = boundary.end()
        spans.append((start, len(text)))
        return [(a, b) for a, b in spans if text[a:b].strip()]

    def _section_header(self, section: str) -> str | None:
        first = section.strip().splitlines()[0].strip()
        if _MARKDOWN_HEADING.match(first):
            return first.lstrip("#").strip()
        if first.isupper() and 3 <= len(first) <= 60:
            return first
        return None

    def _split_recursive(self, text: str, separators: list[str]) -> list[str]:
        if len(text) <= self.chunk_size:
            return [text]
        separator = separators[0]
        if separator == "":
            return [text[i : i + self.chunk_size] for i in range(0, len(text), self.chunk_size)]
        parts = text.split(separator)
        if len(parts) == 1:
            return self._split_recursive(text, separators[1:])
        output: list[str] = []
        for idx, part in enumerate(parts):
            suffix = separator if idx < len(parts) - 1 else ""
            piece = f"{part}{suffix}"
            if len(piece) > self.chunk_size:
                output.extend(self._split_recursive(piece, separators[1:]))
            elif piece:
                output.append(piece)
        return output

    def _overlap_start(self, text: str, start: int, end: int) -> int:
        """Where the next chunk begins so that it repeats the end of this one."""
        if self.chunk_overlap == 0:
            return end
        begin = max(end - self.chunk_overlap, start)
        if begin > start and text[begin : begin + 1].strip():
            # Never start the overlap mid-word: advance to the next boundary.
            space = text.find(" ", begin, end)
            if space != -1:
                begin = space + 1
        return begin
