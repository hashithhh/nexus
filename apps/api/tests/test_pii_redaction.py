"""PII detection/redaction — Phase 9.

Three layers: the shared detector (`app.core.pii.redact_pii`) in isolation,
its wiring into document ingestion (`DocumentTextExtractor`), and its wiring
into memory storage (`PersistentMemoryService`) — the two integration points
the compliance layer requires.
"""

from __future__ import annotations

import uuid

import pytest

from app.core.pii import redact_pii
from app.memory.persistent import PersistentMemoryService
from app.models.user import User
from app.rag.ingestion.extractors import DocumentTextExtractor

# ------------------------------------------------------------------ redact_pii


def test_clean_text_is_untouched():
    result = redact_pii("The quick brown fox jumps over the lazy dog.")
    assert result.text == "The quick brown fox jumps over the lazy dog."
    assert result.categories == []
    assert result.count == 0


def test_empty_text_is_untouched():
    result = redact_pii("")
    assert result.text == ""
    assert result.count == 0


def test_email_is_redacted():
    result = redact_pii("Reach me at jane.doe+work@example.co.uk for details.")
    assert "jane.doe+work@example.co.uk" not in result.text
    assert "[REDACTED_EMAIL]" in result.text
    assert result.categories == ["email"]
    assert result.count == 1


def test_ssn_is_redacted():
    result = redact_pii("My SSN is 123-45-6789, please keep it safe.")
    assert "123-45-6789" not in result.text
    assert "[REDACTED_SSN]" in result.text
    assert "ssn" in result.categories


def test_valid_credit_card_is_redacted():
    # 4111111111111111 is the standard Luhn-valid Visa test number.
    result = redact_pii("Charge card 4111 1111 1111 1111 please.")
    assert "4111 1111 1111 1111" not in result.text
    assert "[REDACTED_CARD]" in result.text
    assert "credit_card" in result.categories


def test_luhn_invalid_digit_run_is_not_redacted():
    """A random 16-digit id shouldn't be over-redacted just because it's
    card-shaped — only Luhn-valid runs are treated as card numbers."""
    result = redact_pii("Order reference 1234567890123456 for tracking.")
    assert "1234567890123456" in result.text
    assert "credit_card" not in result.categories


def test_phone_number_is_redacted():
    result = redact_pii("Call me at (415) 555-0132 tomorrow.")
    assert "(415) 555-0132" not in result.text
    assert "[REDACTED_PHONE]" in result.text
    assert "phone" in result.categories


def test_multiple_categories_in_one_pass():
    result = redact_pii("Email jane@example.com or call 415-555-0132.")
    assert set(result.categories) == {"email", "phone"}
    assert result.count == 2


# -------------------------------------------------------- DocumentTextExtractor


def test_extractor_redacts_pii_by_default():
    extractor = DocumentTextExtractor()
    content = b"Contact the author at jane@example.com with questions."
    doc = extractor.extract("notes.txt", content, "text/plain")
    assert "jane@example.com" not in doc.text
    assert doc.metadata["pii_redacted"] is True
    assert "email" in doc.metadata["pii_categories"]


def test_extractor_can_disable_redaction():
    extractor = DocumentTextExtractor(redact_pii=False)
    content = b"Contact the author at jane@example.com with questions."
    doc = extractor.extract("notes.txt", content, "text/plain")
    assert "jane@example.com" in doc.text
    assert "pii_redacted" not in doc.metadata


def test_extractor_leaves_clean_text_unflagged():
    extractor = DocumentTextExtractor()
    doc = extractor.extract("notes.txt", b"Nothing sensitive here.", "text/plain")
    assert "pii_redacted" not in doc.metadata


# ------------------------------------------------------- PersistentMemoryService


@pytest.mark.asyncio
async def test_create_memory_redacts_pii(db_session):
    user = User(email="pii.owner@example.com", hashed_password="x", full_name="Owner")
    db_session.add(user)
    await db_session.flush()

    service = PersistentMemoryService(db_session)
    memory = await service.create_memory(
        content="You can reach me at jane@example.com any time.",
        owner_id=user.id,
    )

    assert "jane@example.com" not in memory.content
    assert memory.memory_metadata["pii_redacted"] is True
    assert "email" in memory.memory_metadata["pii_categories"]


@pytest.mark.asyncio
async def test_update_memory_redacts_new_content(db_session):
    user = User(email="pii.updater@example.com", hashed_password="x", full_name="Updater")
    db_session.add(user)
    await db_session.flush()

    service = PersistentMemoryService(db_session)
    memory = await service.create_memory(content="Nothing sensitive yet.", owner_id=user.id)

    updated = await service.update_memory(
        memory.id, content="New number is 415-555-0132, call anytime."
    )

    assert "415-555-0132" not in updated.content
    assert updated.memory_metadata["pii_redacted"] is True
    assert "phone" in updated.memory_metadata["pii_categories"]


@pytest.mark.asyncio
async def test_create_memory_without_pii_is_not_flagged(db_session):
    user = User(email="pii.clean@example.com", hashed_password="x", full_name="Clean")
    db_session.add(user)
    await db_session.flush()

    service = PersistentMemoryService(db_session)
    memory = await service.create_memory(content="User prefers dark mode.", owner_id=user.id)

    assert "pii_redacted" not in memory.memory_metadata


@pytest.mark.asyncio
async def test_pii_redaction_disabled_via_settings(db_session, monkeypatch):
    from app.core import config

    settings = config.get_settings()
    monkeypatch.setattr(settings, "pii_redaction_enabled", False)

    user = User(email=f"pii.off.{uuid.uuid4().hex}@example.com", hashed_password="x")
    db_session.add(user)
    await db_session.flush()

    service = PersistentMemoryService(db_session)
    memory = await service.create_memory(
        content="Email me at jane@example.com please.", owner_id=user.id
    )

    assert "jane@example.com" in memory.content
    assert "pii_redacted" not in memory.memory_metadata
