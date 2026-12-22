"""The entailment claim check: windows, verdict rules and what gets stored.

The rules run against a stub model, so they need no download. The last tests
use the real model and are skipped when it is not installed.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

from app.attribution import engine as engine_module
from app.attribution import entailment
from app.attribution.engine import CausalAttributionEngine
from app.attribution.entailment import EntailmentModel, split_sentences
from app.core.config import get_settings, reset_settings_cache
from app.models.attribution import AttributionRetrieval
from app.rag.ingestion.extractors import document_heading

INSTALLED = Path(get_settings().minilm_dir).expanduser() / "entailment"


class StubModel(EntailmentModel):
    """Scores by lookup: text -> (contradiction, entailment)."""

    def __init__(self, table: dict[str, tuple[float, float]]) -> None:
        self.table = table
        self.seen: list[str] = []

    def scores(self, pairs):
        self.seen += [text for text, _ in pairs]
        return [self.table.get(text, (0.0, 0.0)) for text, _ in pairs]


def full(_: str) -> float:
    return 1.0


def test_wrapped_pdf_lines_are_rejoined_but_headings_stay_apart() -> None:
    text = "Safety\nHeadaches were reported by\nnineteen people. Nobody\nleft early.\n\nLimits"
    assert split_sentences(text) == [
        "Safety",
        "Headaches were reported by nineteen people.",
        "Nobody left early.",
        "Limits",
    ]


def test_one_sentence_that_implies_the_claim_supports_it() -> None:
    model = StubModel({"The lamp is blue.": (0.0, 0.95)})
    result = model.judge("The lamp is blue.", ["It rains.", "Hot day. The lamp is blue."], full)
    assert (result.verdict, result.passage, result.evidence) == (
        "supported",
        1,
        "The lamp is blue.",
    )
    assert "Hot day. The lamp is blue." not in model.seen  # settled without wider windows


def test_a_claim_may_need_two_neighbouring_sentences() -> None:
    model = StubModel({"Ana runs the lab. She was hired in May.": (0.0, 0.9)})
    result = model.judge("Ana was hired in May.", ["Ana runs the lab. She was hired in May."], full)
    assert result.verdict == "supported"


def test_the_model_is_told_which_document_a_sentence_is_from() -> None:
    model = StubModel({"Larkspur study: 187 people finished.": (0.0, 0.9)})
    result = model.judge(
        "187 people finished the Larkspur study.",
        ["187 people finished."],
        full,
        ["Larkspur study"],
    )
    assert (result.verdict, result.evidence) == ("supported", "187 people finished.")


async def test_a_year_in_the_title_counts_as_a_number_in_the_source(
    db_session, monkeypatch
) -> None:
    model = StubModel({"scan, Bridge report 2026: The plate reached 11 percent.": (0.0, 0.9)})
    monkeypatch.setattr(engine_module, "get_entailment_model", lambda: model)
    passage = AttributionRetrieval(
        id=uuid.uuid4(),
        content="The plate reached 11 percent.",
        document_title="scan.pdf",
        heading="Bridge report 2026",
    )
    (scored,) = await CausalAttributionEngine(db_session).score(
        "The plate reached 11 percent in the 2026 report.", [passage]
    )
    assert scored.supported


@pytest.mark.parametrize(
    ("file", "heading", "name"),
    [
        ("solstice-brochure.pdf", "Meet Solstice", "solstice brochure, Meet Solstice"),
        ("field_report.pdf", "Solstice: field report", "Solstice: field report"),
        ("notes.txt", None, "notes"),
        (None, None, ""),
    ],
)
def test_a_document_is_named_by_file_and_title(file, heading, name) -> None:
    passage = AttributionRetrieval(document_title=file, heading=heading)
    assert engine_module._document_name(passage) == name


@pytest.mark.parametrize(
    ("text", "heading"),
    [
        ("\n# Larkspur sleep study\n\nBody.", "Larkspur sleep study"),
        ("The trial began in May and ended in June.\nMore text.", None),
        ("---\n2026\n", None),
        ("", None),
    ],
)
def test_the_first_line_is_a_heading_only_when_it_reads_like_one(text, heading) -> None:
    assert document_heading(text) == heading


def test_sentences_from_different_passages_are_never_joined() -> None:
    model = StubModel({})
    model.judge("Any claim at all.", ["First passage.", "Second passage."], full)
    assert model.seen == ["First passage.", "Second passage."]


def test_contradiction_needs_a_sentence_about_the_same_thing() -> None:
    model = StubModel({"The lamp is red.": (0.99, 0.0)})
    near = model.judge("The lamp is blue.", ["The lamp is red."], lambda _: 0.5)
    far = model.judge("The lamp is blue.", ["The lamp is red."], lambda _: 0.1)
    assert (near.verdict, near.evidence) == ("contradicted", "The lamp is red.")
    assert (far.verdict, far.evidence) == ("not_found", None)


async def _score(db_session, monkeypatch, model, claim: str, passage: str):
    monkeypatch.setattr(engine_module, "get_entailment_model", lambda: model)
    retrievals = [AttributionRetrieval(id=uuid.uuid4(), content=passage)]
    (scored,) = await CausalAttributionEngine(db_session).score(claim, retrievals)
    return scored


async def test_a_wrong_number_is_never_supported(db_session, monkeypatch) -> None:
    source = "The trial measured 24 panels."
    model = StubModel({source: (0.0, 0.99)})
    right = await _score(db_session, monkeypatch, model, "The trial measured 24 panels.", source)
    wrong = await _score(db_session, monkeypatch, model, "The trial measured 31 panels.", source)
    assert (right.supported, right.checked_by) == (True, "entailment")
    assert not wrong.supported


async def test_without_the_model_words_decide(db_session, monkeypatch) -> None:
    source = "The audit counted the pallets twice."
    scored = await _score(db_session, monkeypatch, None, source, source)
    assert (scored.supported, scored.checked_by) == (True, "lexical")


@pytest.fixture
def settings_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MINILM_DIR", str(tmp_path))
    yield monkeypatch, tmp_path
    monkeypatch.undo()
    reset_settings_cache()
    entailment._load.cache_clear()


def test_auto_works_without_the_files_but_refuses_altered_ones(settings_env) -> None:
    monkeypatch, directory = settings_env
    monkeypatch.setenv("CLAIM_CHECK", "auto")
    reset_settings_cache()
    assert entailment.get_entailment_model() is None
    pytest.importorskip("onnxruntime")
    (directory / "entailment").mkdir()
    (directory / "entailment" / "model_quint8_avx2.onnx").write_bytes(b"not the pinned model")
    with pytest.raises(ValueError, match="incorrect model file"):
        entailment.get_entailment_model()
    assert os.environ["ORT_DISABLE_TELEMETRY"] == "1"


@pytest.mark.skipif(not INSTALLED.is_dir(), reason="run scripts/fetch_semantic.py")
@pytest.mark.parametrize(
    ("claim", "verdict"),
    [
        ("The warehouse opened in spring.", "supported"),
        ("The warehouse did not open in spring.", "contradicted"),
        ("The warehouse has a canteen.", "not_found"),
    ],
)
def test_real_model_reads_for_meaning(claim: str, verdict: str) -> None:
    model = EntailmentModel(INSTALLED)
    passages = ["The warehouse opened in spring. It employs forty people."]
    assert model.judge(
        claim, passages, full if verdict != "not_found" else lambda _: 0.3
    ).verdict == (verdict)
