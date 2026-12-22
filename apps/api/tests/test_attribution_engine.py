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


def test_a_changed_number_is_not_supported_by_the_original_figure() -> None:
    """Most words match, but the one fact that matters does not."""
    evidence = "The south field trial measured solar panel efficiency at 24 percent."
    scorer = CausalScorer([evidence, "Unrelated notes about cafeteria opening hours."])
    true_terms = CausalScorer._terms(evidence)
    false_terms = CausalScorer._terms(evidence.replace("24", "31"))

    true_support, _ = scorer.contributions(true_terms, similarities=[0.9, 0.0])
    false_support, _ = scorer.contributions(false_terms, similarities=[0.9, 0.0])

    assert true_support > 0.8
    assert false_support == pytest.approx(0.0, abs=1e-9)


def test_a_claim_is_credited_only_for_the_numbers_its_chunks_contain() -> None:
    scorer = CausalScorer(
        [
            "The team tested 36 panels.",
            "The trial lasted 14 days.",
        ]
    )
    terms = CausalScorer._terms("The team tested 36 panels over 14 days.")
    full, scored = scorer.contributions(terms, similarities=[0.0, 0.0])

    # Each chunk alone carries one of the two numbers, so neither suffices...
    assert scored[0][1] < full and scored[1][1] < full
    # ...and each is necessary: removing it loses a number.
    assert scored[0][0] > 0.0 and scored[1][0] > 0.0


# ------------------------------------------------------------------ end to end


async def test_one_wrong_number_makes_a_claim_unsupported(db_session) -> None:
    chunk = "On 9 May the Kestrel API returned errors for 47 minutes."
    retrievals = [AttributionRetrieval(id=uuid.uuid4(), content=chunk)]
    engine = CausalAttributionEngine(db_session)

    right = await engine.score("The Kestrel API returned errors for 47 minutes.", retrievals)
    wrong = await engine.score(
        "On 16 May the Kestrel API returned errors for 47 minutes.", retrievals
    )

    assert right[0].supported
    assert not wrong[0].supported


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


@pytest.mark.parametrize(
    ("source", "claim", "expected"),
    [
        (".5", "5", False),
        (".5", "0.5", True),
        ("0.50", "0.5", True),
        (".5 percent", "5 percent", False),
        (".50%", "0.5 percent", True),
        ("-.5", "-0.5", True),
        ("-.5", ".5", False),
        ("1,200", "1200", True),
        ("4 panels", "9 panels", False),
        ("24.2 percent", "24.8 percent", False),
        ("24.20 percent", "24.2%", True),
        ("1,500 panels", "1500 panels [1]", True),
        ("-5 degrees", "5 degrees", False),
        ("24 panels and 36 sensors", "36 panels and 24 sensors", False),
        ("24 panels and 36 sensors", "24 panels and 36 sensors", True),
    ],
)
async def test_quantity_support(db_session, source, claim, expected):
    retrievals = [AttributionRetrieval(id=uuid.uuid4(), content=f"The trial measured {source}.")]
    result = await CausalAttributionEngine(db_session).score(
        f"The trial measured {claim}.", retrievals
    )
    assert result[0].supported is expected


@pytest.mark.parametrize(("text", "number"), [("in 2024.", "2024"), ("version 3.", "3")])
def test_integer_before_sentence_period(text, number):
    assert CausalScorer._terms(text) == CausalScorer._terms(text[:-1])
    assert number in CausalScorer._terms(text)
