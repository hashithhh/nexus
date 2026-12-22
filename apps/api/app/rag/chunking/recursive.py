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

    def chunk(self, text: str, metadata: dict[str, Any] | None = None) -> list[TextChunk]:
        clean_text = text.strip()
        if not clean_text:
            return []
        chunks: list[TextChunk] = []
        for section in self._split_sections(clean_text):
            section_meta = dict(metadata or {})
            header = self._section_header(section)
            if header:
                section_meta["section"] = header
            pieces = self._split_recursive(section, self.separators)
            buffer = ""
            for piece in pieces:
                candidate = piece if not buffer else f"{buffer}{piece}"
                if len(candidate) <= self.chunk_size:
                    buffer = candidate
                    continue
                if buffer:
                    chunks.append(self._make_chunk(clean_text, buffer, len(chunks), section_meta))
                    buffer = self._overlap_tail(buffer) + piece
                while len(buffer) > self.chunk_size:
                    head = buffer[: self.chunk_size]
                    chunks.append(self._make_chunk(clean_text, head, len(chunks), section_meta))
                    buffer = self._overlap_tail(head) + buffer[self.chunk_size :]
            if buffer.strip():
                chunks.append(self._make_chunk(clean_text, buffer, len(chunks), section_meta))
        return chunks

    def _split_sections(self, text: str) -> list[str]:
        """Split at section boundaries so chunks never straddle two sections."""
        parts = [part for part in _SECTION_BOUNDARY.split(text) if part.strip()]
        return parts or [text]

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

    def _overlap_tail(self, text: str) -> str:
        if self.chunk_overlap == 0:
            return ""
        tail = text[-self.chunk_overlap :]
        if len(text) > self.chunk_overlap and tail[:1].strip() and " " in tail:
            # Never start the overlap mid-word: advance to the next boundary.
            tail = tail[tail.index(" ") + 1 :]
        return tail

    def _make_chunk(
        self, full_text: str, chunk_text: str, index: int, metadata: dict[str, Any] | None
    ) -> TextChunk:
        stripped = chunk_text.strip()
        start = full_text.find(stripped)
        if start < 0:
            start = 0
        return TextChunk(
            text=stripped,
            index=index,
            start_char=start,
            end_char=start + len(stripped),
            metadata={**(metadata or {}), "chunk_index": index},
        )
