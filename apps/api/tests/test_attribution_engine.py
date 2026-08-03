"""Phase 6 Stage 2 — claim decomposition and causal attribution.

The discriminating tests here are the counterfactual ones: they prove the
engine measures *contribution* rather than similarity. A chunk whose content is
duplicated elsewhere in the retrieved set must score near-zero necessity even
though it looks maximally similar, and a claim no chunk supports must be
flagged rather than silently attributed to the nearest neighbour.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.attribution.capture import AttributionCaptureService
from app.attribution.claims import ClaimDecomposer
from app.attribution.engine import CausalAttributionEngine, CausalScorer
from app.models.attribution import AttributionClaim, AttributionEdge, AttributionRetrieval
from app.models.user import User
from app.rag.retrieval.service import RetrievalService

# --------------------------------------------------------------- decomposition


def test_decomposer_splits_sentences_and_keeps_offsets() -> None:
    answer = "The panel is 24% efficient. It carries a 25 year warranty."
    claims = ClaimDecomposer().decompose(answer)

    assert len(claims) == 2
    assert claims[0].text == "The panel is 24% efficient."
    assert claims[1].text == "It carries a 25 year warranty."
    # Offsets must point back at the exact original text.
    for claim in claims:
        assert answer[claim.char_start : claim.char_end] == claim.text


def test_decomposer_drops_non_assertions() -> None:
    answer = (
        "### Summary\n"
        "The Zephyr panel reaches 24 percent efficiency.\n"
        "- It ships with a 25 year warranty.\n"
        "What about pricing?\n"
        "Source: solar.txt\n"
    )
    texts = [c.text for c in ClaimDecomposer().decompose(answer)]

    assert "The Zephyr panel reaches 24 percent efficiency." in texts
    assert "It ships with a 25 year warranty." in texts  # bullet marker stripped
    assert not any(t.startswith("Source:") for t in texts)
    assert not any(t.endswith("?") for t in texts)
    assert not any("Summary" in t for t in texts)


def test_decomposer_ignores_grounded_refusal() -> None:
    answer = "I cannot find that information in the uploaded sources."
    assert ClaimDecomposer().decompose(answer) == []


# ------------------------------------------------------------------ causality


def test_unique_evidence_scores_higher_than_irrelevant_chunk() -> None:
    chunks = [
        "The Zephyr solar panel reaches 24 percent efficiency in lab conditions.",
        "Our office cafeteria serves lunch between noon and two.",
    ]
    scorer = CausalScorer(chunks)
    claim_terms = CausalScorer._terms("The Zephyr panel is 24 percent efficient.")
    _, scored = scorer.contributions(claim_terms, similarities=[0.0, 0.0])

    evidence_causal = scored[0][2]
    irrelevant_causal = scored[1][2]
    assert evidence_causal > irrelevant_causal
    assert irrelevant_causal == pytest.approx(0.0, abs=1e-9)


def test_duplicate_chunk_has_near_zero_necessity() -> None:
    """The counterfactual test: redundancy kills necessity, not similarity."""
    evidence = "The Zephyr solar panel reaches 24 percent efficiency."
    scorer = CausalScorer([evidence, evidence])  # identical, both maximally similar
    claim_terms = CausalScorer._terms("The Zephyr panel is 24 percent efficient.")
    _, scored = scorer.contributions(claim_terms, similarities=[0.9, 0.9])

    necessity_a, sufficiency_a, _ = scored[0]
    necessity_b, sufficiency_b, _ = scored[1]
    # Removing either changes nothing — the other still supports the claim.
    assert necessity_a == pytest.approx(0.0, abs=1e-9)
    assert necessity_b == pytest.approx(0.0, abs=1e-9)
    # But each alone genuinely does support it.
    assert sufficiency_a > 0.5
    assert sufficiency_b > 0.5


def test_sole_evidence_has_positive_necessity() -> None:
    """Remove the only chunk carrying the specifics and support must drop."""
    scorer = CausalScorer(
        [
            "The Zephyr solar panel reaches 24 percent efficiency.",
            "Unrelated notes about cafeteria opening hours.",
        ]
    )
    claim_terms = CausalScorer._terms("The Zephyr panel is 24 percent efficient.")
    full, scored = scorer.contributions(claim_terms, similarities=[0.0, 0.0])

    assert full > 0.0
    assert scored[0][0] > 0.0  # necessity of the sole evidence chunk


# ------------------------------------------------------------------ end to end


async def _make_user(db, email: str) -> User:
    user = User(email=email, hashed_password="x", full_name=email.split("@")[0])
    db.add(user)
    await db.flush()
    return user


@pytest.mark.asyncio
async def test_analyze_persists_claims_and_edges(db_session) -> None:
    user = await _make_user(db_session, "engine.user@example.com")
    await RetrievalService(db_session).ingest_document(
        filename="solar.txt",
        content=(
            b"The Zephyr solar panel reaches 24 percent efficiency and ships "
            b"with a 25 year warranty."
        ),
        content_type="text/plain",
        owner_id=user.id,
    )

    run = await AttributionCaptureService(db_session).capture(
        message_id=uuid.uuid4(),
        query="What efficiency does the Zephyr panel in my documents reach?",
        answer="The Zephyr panel reaches 24 percent efficiency. Source: solar.txt",
        user_id=user.id,
    )
    scored = await CausalAttributionEngine(db_session).analyze(run)

    assert run.status == "completed"
    assert run.completed_at is not None
    # The citation line is not a claim.
    assert len(scored) == 1
    assert scored[0].supported is True

    claims = (
        (
            await db_session.execute(
                select(AttributionClaim).where(AttributionClaim.run_id == run.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(claims) == 1
    edges = (
        (
            await db_session.execute(
                select(AttributionEdge).where(AttributionEdge.claim_id == claims[0].id)
            )
        )
        .scalars()
        .all()
    )
    assert edges, "expected at least one causal edge"
    top = min(edges, key=lambda e: e.rank)
    assert top.causal_score > 0.0

    # The top edge points at a real captured chunk containing the evidence.
    retrieval = (
        await db_session.execute(
            select(AttributionRetrieval).where(AttributionRetrieval.id == top.retrieval_id)
        )
    ).scalar_one()
    assert "Zephyr" in retrieval.content


@pytest.mark.asyncio
async def test_unsupported_claim_is_flagged(db_session) -> None:
    """A claim the retrieved set cannot back is marked unsupported."""
    user = await _make_user(db_session, "engine.hallucination@example.com")
    await RetrievalService(db_session).ingest_document(
        filename="solar.txt",
        content=b"The Zephyr solar panel reaches 24 percent efficiency.",
        content_type="text/plain",
        owner_id=user.id,
    )

    run = await AttributionCaptureService(db_session).capture(
        message_id=uuid.uuid4(),
        query="Tell me about the Zephyr panel in my documents",
        answer=(
            "The Zephyr panel reaches 24 percent efficiency. "
            "It was designed by engineers in Reykjavik using tidal turbine patents."
        ),
        user_id=user.id,
    )
    scored = await CausalAttributionEngine(db_session).analyze(run)

    assert len(scored) == 2
    by_text = {s.claim.text: s for s in scored}
    grounded = by_text["The Zephyr panel reaches 24 percent efficiency."]
    invented = by_text["It was designed by engineers in Reykjavik using tidal turbine patents."]
    assert grounded.supported is True
    assert invented.supported is False
    assert invented.support < grounded.support
