"""Document text extraction for supported RAG file types."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from app.core.config import get_settings
from app.core.exceptions import ValidationError
from app.core.pii import redact_pii


@dataclass(frozen=True)
class ExtractedDocument:
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)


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
            text, metadata = self._extract_pdf(content)
        else:
            text = content.decode("utf-8", errors="replace")
            metadata = {"page_count": None}
        cleaned = self.clean_text(text)
        combined_metadata = {
            **metadata,
            "filename": filename,
            "content_type": content_type or "application/octet-stream",
            "extension": suffix,
        }
        if self._redact_pii:
            redaction = redact_pii(cleaned)
            if redaction.count:
                cleaned = redaction.text
                combined_metadata["pii_redacted"] = True
                combined_metadata["pii_categories"] = redaction.categories
                combined_metadata["pii_redaction_count"] = redaction.count
        return ExtractedDocument(text=cleaned, metadata=combined_metadata)

    def _extract_pdf(self, content: bytes) -> tuple[str, dict[str, Any]]:
        try:
            from pypdf import PdfReader
        except ImportError as e:  # pragma: no cover
            raise ValidationError("PDF extraction requires pypdf to be installed") from e

        from io import BytesIO

        try:
            reader = PdfReader(BytesIO(content))
            pages = [page.extract_text() or "" for page in reader.pages]
        except Exception as exc:
            raise ValidationError("Could not read PDF. Upload a valid, unlocked PDF.") from exc
        return "\n\n".join(pages), {"page_count": len(reader.pages)}

    def clean_text(self, text: str) -> str:
        text = text.replace("\x00", " ")
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()
