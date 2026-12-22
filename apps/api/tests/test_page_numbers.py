"""PDF page numbers must survive cleaning, redaction and chunking."""

from __future__ import annotations

import pytest

from app.rag.chunking.recursive import RecursiveTextChunker
from app.rag.ingestion.extractors import DocumentTextExtractor, ExtractedDocument


def make_pdf(pages: list[str]) -> bytes:
    """A minimal text PDF, one Helvetica line per page line."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{' '.join(f'{4 + 2 * i} 0 R' for i in range(len(pages)))}] "
        f"/Count {len(pages)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, page in enumerate(pages):
        lines = "".join(f"({line}) Tj 0 -14 Td " for line in page.splitlines())
        stream = f"BT /F1 10 Tf 40 760 Td {lines}ET".encode()
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>".encode()
        )
        objects.append(b"<< /Length %d >> stream\n%s\nendstream" % (len(stream), stream))
    body, offsets = b"%PDF-1.4\n", []
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(body))
        body += b"%d 0 obj %s endobj\n" % (number, obj)
    table = b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    return (
        body
        + b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
        + table
        + b"trailer << /Root 1 0 R /Size %d >>\nstartxref\n%d\n%%%%EOF\n"
        % (len(objects) + 1, len(body))
    )


def extract(pages: list[str], *, redact_pii: bool = False) -> ExtractedDocument:
    return DocumentTextExtractor(redact_pii=redact_pii).extract("notes.pdf", make_pdf(pages))


def chunk(document: ExtractedDocument, size: int = 200, overlap: int = 50):
    chunker = RecursiveTextChunker(chunk_size=size, chunk_overlap=overlap)
    return chunker.chunk(document.text, document.metadata, page_starts=document.page_starts)


def test_every_chunk_names_the_pages_its_text_came_from() -> None:
    pages = [
        "\n".join(f"Page {p} line {n} describes sensor {p}{n} in detail." for n in range(6))
        for p in (1, 2, 3)
    ]
    chunks = chunk(extract(pages))
    assert len(chunks) > 3
    for piece in chunks:
        named = {p for p in (1, 2, 3) if f"Page {p} line" in piece.text}
        first, last = piece.metadata["page_start"], piece.metadata["page_end"]
        assert named <= set(range(first, last + 1))
        assert last - first <= 1


def test_redaction_and_blank_pages_do_not_shift_page_numbers() -> None:
    long_mail = "Send every maintenance question to the site team first. " * 2
    long_mail += "Then write to " + "a" * 80 + "@example.com today."
    document = extract([long_mail, "", "The reactor vent opens on page three."], redact_pii=True)
    assert document.metadata["pii_redaction_count"] == 1
    assert document.metadata["page_count"] == 3
    (piece,) = [c for c in chunk(document, 100, 0) if "reactor" in c.text]
    assert (piece.metadata["page_start"], piece.metadata["page_end"]) == (3, 3)


def test_repeated_text_is_placed_where_it_occurs() -> None:
    same = "Confidential draft for internal review only. " * 4
    chunks = chunk(extract([same, same, same]), 190, 0)
    assert [c.metadata["page_start"] for c in chunks] == [1, 2, 3]
    assert len({c.start_char for c in chunks}) == 3


def test_plain_text_has_no_page_number() -> None:
    document = DocumentTextExtractor(redact_pii=False).extract("a.txt", b"Plain text document.")
    (piece,) = chunk(document)
    assert document.page_starts == []
    assert "page_start" not in piece.metadata


@pytest.mark.parametrize("overlap", [0, 60])
def test_offsets_always_point_at_the_chunk_text(overlap: int) -> None:
    text = "\n\n".join(["Same words here. " * 9, "# Part two", "Same words here. " * 9])
    for piece in RecursiveTextChunker(150, overlap).chunk(text):
        assert text[piece.start_char : piece.end_char] == piece.text
