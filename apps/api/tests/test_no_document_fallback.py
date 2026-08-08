"""What the model is told when nothing relevant was retrieved.

Companion to `test_retrieval_relevance.py`: that file proves retrieval returns
empty for an off-topic question, this one proves the empty case produces a
sensible prompt rather than an invitation to invent a citation.

The load-bearing test is `test_the_general_knowledge_path_forbids_a_source_line`.
This is the path where a fabricated "Source: resume.pdf" is *most* likely —
the model has no context to anchor to, and earlier turns in the conversation
may have established the habit — and it was previously the one path where the
rule against it was not sent.
"""

from __future__ import annotations

import pytest

from app.memory.retrieval_fusion import build_grounded_prompt

QUERY = "which is better ai agent according to you"


def test_the_general_knowledge_path_forbids_a_source_line() -> None:
    """No context, non-document question → answer freely, cite nothing."""
    prompt = build_grounded_prompt(QUERY, context="", route="both")

    assert "Source line" in prompt
    assert "general knowledge" in prompt
    assert QUERY in prompt


def test_the_general_knowledge_path_keeps_the_hygiene_rules() -> None:
    """Dropping these let internal labels and process narration leak out."""
    prompt = build_grounded_prompt(QUERY, context="", route="both")

    assert "Never mention or quote the context sections" in prompt
    assert "never invent source names" in prompt


def test_a_document_question_with_no_matches_still_refuses() -> None:
    """Asking *about the documents* is different from asking anything else.

    Here the honest answer is "not in your files", not a general-knowledge
    guess dressed up as a document answer.
    """
    prompt = build_grounded_prompt(
        "what does my resume say about kubernetes", context="", route="documents"
    )

    assert "I cannot find that information in the uploaded sources." in prompt
    assert "general knowledge" not in prompt


def test_retrieved_context_still_gets_grounding_rules() -> None:
    """The fallback must not weaken the case where evidence does exist."""
    prompt = build_grounded_prompt(
        "what efficiency does the panel reach",
        context="Document Context:\nThe Zephyr panel reaches 24 percent.",
        route="documents",
    )

    assert "Answer ONLY with information present in the context above" in prompt
    assert "Zephyr" in prompt


@pytest.mark.parametrize("route", ["both", "memories"])
def test_every_non_document_route_gets_the_fallback(route) -> None:
    """Routing is keyword-based and imprecise, so the guard cannot depend on
    the router having classified the query correctly."""
    prompt = build_grounded_prompt(QUERY, context="", route=route)

    assert "do not add a Source line" in prompt
