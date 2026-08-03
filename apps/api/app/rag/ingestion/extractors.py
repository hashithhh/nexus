"""Document text extraction for supported RAG file types."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

from app.core.exceptions import ValidationError


@dataclass(frozen=True)
class ExtractedDocument:
    text: str
    metadata: dict = field(default_factory=dict)


class DocumentTextExtractor:
    supported_extensions: ClassVar[set[str]] = {".pdf", ".txt", ".md", ".markdown"}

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
        return ExtractedDocument(
            text=self.clean_text(text),
            metadata={
                **metadata,
                "filename": filename,
                "content_type": content_type or "application/octet-stream",
                "extension": suffix,
            },
        )

    def _extract_pdf(self, content: bytes) -> tuple[str, dict]:
        try:
            from pypdf import PdfReader
        except ImportError as e:  # pragma: no cover
            raise ValidationError("PDF extraction requires pypdf to be installed") from e

        from io import BytesIO

        reader = PdfReader(BytesIO(content))
        pages = [page.extract_text() or "" for page in reader.pages]
        return "\n\n".join(pages), {"page_count": len(reader.pages)}

    def clean_text(self, text: str) -> str:
        text = text.replace("\x00", " ")
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()
