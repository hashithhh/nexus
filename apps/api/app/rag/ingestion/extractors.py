"""Document text extraction for supported RAG file types."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from app.core.config import get_settings
from app.core.exceptions import ValidationError
from app.core.pii import redact_pii

# About 300,000 words. Each part of it has to be embedded.
MAX_TEXT_CHARS = 2_000_000


@dataclass(frozen=True)
class ExtractedDocument:
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)
    # (page number, offset in text) for each PDF page that has text.
    page_starts: list[tuple[int, int]] = field(default_factory=list)


class DocumentTextExtractor:
    supported_extensions: ClassVar[set[str]] = {".pdf", ".txt", ".md", ".markdown"}

    def __init__(self, *, redact_pii: bool | None = None) -> None:
        # Phase 9: redact structured PII (emails, phone numbers, SSNs, card
        # numbers) out of extracted text before it is chunked and embedded —
        # once a chunk is embedded, the PII is baked into the vector too.
        # `redact_pii=` lets callers (tests, a future opt-out endpoint)
        # override the settings default explicitly.
        self._redact_pii = (
            get_settings().pii_redaction_enabled if redact_pii is None else redact_pii
        )

    def extract(
        self, filename: str, content: bytes, content_type: str | None = None
    ) -> ExtractedDocument:
        suffix = Path(filename).suffix.lower()
        if suffix not in self.supported_extensions:
            raise ValidationError("Unsupported document type", filename=filename)
        if suffix == ".pdf":
            pages = self._extract_pdf(content)
            page_count = len(pages)
        else:
            pages = [content.decode("utf-8", errors="replace")]
            page_count = None
        metadata: dict[str, Any] = {
            "page_count": page_count,
            "filename": filename,
            "content_type": content_type or "application/octet-stream",
            "extension": suffix,
        }
        # Clean and redact page by page. Both change the length of the text, so
        # page offsets are only correct when taken afterwards.
        text = ""
        page_starts: list[tuple[int, int]] = []
        categories: list[str] = []
        redactions = 0
        for number, page in enumerate(pages, start=1):
            cleaned = self.clean_text(page)
            if self._redact_pii:
                redaction = redact_pii(cleaned)
                cleaned = redaction.text
                redactions += redaction.count
                categories.extend(c for c in redaction.categories if c not in categories)
            if not cleaned:
                continue
            if text:
                text += "\n\n"
            if page_count is not None:
                page_starts.append((number, len(text)))
            text += cleaned
        if not text:
            raise ValidationError(
                "No readable text found. For scans, upload a PDF with a text layer."
            )
        if len(text) > MAX_TEXT_CHARS:
            raise ValidationError("This file has too much text. Split it into smaller files.")
        if redactions:
            metadata["pii_redacted"] = True
            metadata["pii_categories"] = categories
            metadata["pii_redaction_count"] = redactions
        return ExtractedDocument(text=text, metadata=metadata, page_starts=page_starts)

    def _extract_pdf(self, content: bytes) -> list[str]:
        try:
            from pypdf import PdfReader
        except ImportError as e:  # pragma: no cover
            raise ValidationError("PDF extraction requires pypdf to be installed") from e

        from io import BytesIO

        try:
            return [page.extract_text() or "" for page in PdfReader(BytesIO(content)).pages]
        except Exception as exc:
            raise ValidationError("Could not read PDF. Upload a valid, unlocked PDF.") from exc

    def clean_text(self, text: str) -> str:
        text = text.replace("\x00", " ")
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()


def document_heading(text: str) -> str | None:
    """The first line when it reads like a title. A claim check needs it: a
    sentence deep in a report rarely repeats which report it belongs to."""
    first = next((line.strip(" #\t") for line in text.splitlines() if line.strip(" #\t")), "")
    is_title = 3 <= len(first) <= 120 and not first.endswith((".", ",", ";"))
    return first if is_title and any(c.isalpha() for c in first) else None
