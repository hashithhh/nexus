"""PII detection and redaction — Phase 9 compliance layer.

Shared by document ingestion (`app/rag/ingestion/extractors.py`) and memory
storage (`app/memory/persistent.py`) so the redaction rules live in exactly
one place, mirroring how `app/core/audit.py` centralises credential
redaction rather than letting every call site reinvent it.

Deterministic and regex-based, like `app/memory/extraction.py` (ADR 0006:
code over prompts for behaviour that must be testable). This is a floor, not
a guarantee: it catches structured PII (emails, phone numbers, SSNs, credit
card numbers) reliably and says nothing about free-text disclosures embedded
in prose that isn't shaped like one of these patterns.

Bias is deliberately toward over-redaction: `app/core/audit.py` states the
same tradeoff for credentials — "over-redacting costs a reviewer some
context, under-redacting writes a secret into a table with no delete path."
The same asymmetry applies here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_SSN_PATTERN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
# US-shaped phone numbers only (a deliberate scope limit, not a claim of
# international coverage): optional +1, area code, then two groups of
# three/four digits, separated by matching punctuation. Boundary lookarounds
# stop it from matching the middle of a longer digit run (e.g. a card number
# already redacted below leaves no digits behind for this to see).
_PHONE_PATTERN = re.compile(r"(?<!\d)(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}(?!\d)")
# Candidate digit runs that *could* be a card number; validated with Luhn
# before being treated as one, so a random 16-digit id or order number isn't
# redacted just for looking card-shaped.
_CARD_CANDIDATE_PATTERN = re.compile(r"\b(?:\d[ -]?){13,19}\b")


@dataclass(frozen=True)
class PIIRedactionResult:
    """Outcome of `redact_pii()`. `count` is the number of spans replaced."""

    text: str
    categories: list[str] = field(default_factory=list)
    count: int = 0


def _luhn_valid(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _redact_credit_cards(text: str) -> tuple[str, int]:
    """Replace Luhn-valid digit runs with a tag; leave everything else alone."""
    count = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal count
        digits = re.sub(r"[ -]", "", match.group())
        if 13 <= len(digits) <= 19 and _luhn_valid(digits):
            count += 1
            return "[REDACTED_CARD]"
        return match.group()

    return _CARD_CANDIDATE_PATTERN.sub(_replace, text), count


def redact_pii(text: str) -> PIIRedactionResult:
    """Detect and replace PII spans with category tags.

    Order matters: credit cards are checked before phone numbers so a
    16-digit card run isn't first chopped into a phone-shaped fragment by the
    phone pattern (a card match consumes its digits, leaving nothing for the
    phone pattern to see).
    """
    if not text:
        return PIIRedactionResult(text=text)

    categories: list[str] = []
    total = 0

    redacted, n = _EMAIL_PATTERN.subn("[REDACTED_EMAIL]", text)
    if n:
        categories.append("email")
        total += n

    redacted, n = _SSN_PATTERN.subn("[REDACTED_SSN]", redacted)
    if n:
        categories.append("ssn")
        total += n

    redacted, n = _redact_credit_cards(redacted)
    if n:
        categories.append("credit_card")
        total += n

    redacted, n = _PHONE_PATTERN.subn("[REDACTED_PHONE]", redacted)
    if n:
        categories.append("phone")
        total += n

    return PIIRedactionResult(text=redacted, categories=categories, count=total)
