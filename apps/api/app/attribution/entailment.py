"""Does a passage say what a claim says? A small local entailment model.

Word overlap cannot tell "the audit counted 40 pallets" from "the audit did not
count 40 pallets". A natural language inference (NLI) model reads the claim
next to the source text and scores three outcomes: the text implies the claim,
contradicts it, or does neither.

The model is ``cross-encoder/nli-deberta-v3-xsmall`` (Apache-2.0), 8-bit ONNX,
87 MB, on CPU. ``scripts/fetch_semantic.py`` downloads the pinned files. The
thresholds were chosen on SciFact's training split and on
``evals/claim_probes.json``. Adding the document name was chosen on
``evals/heldout.json``. ``evals/heldout2.json`` was never used to choose anything.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise
from pathlib import Path
from threading import Lock
from typing import Literal

from app.core.config import get_settings
from app.core.logging import get_logger
from app.model_assets import ENTAILMENT, load_model

logger = get_logger(__name__)

# Order of the model's outputs.
_CONTRADICTION, _ENTAILMENT = 0, 1

SUPPORT_THRESHOLD = 0.8
CONTRADICTION_THRESHOLD = 0.9
# The model often reads unrelated text as a contradiction. Only trust it when
# the sentence shares at least this much of the claim's vocabulary.
CONTRADICTION_MIN_OVERLAP = 0.4
# Bounds the work for one claim. The windows closest to the claim are kept.
MAX_WINDOWS = 64
_BATCH = 16

Verdict = Literal["supported", "contradicted", "not_found"]

_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])|\n+")
# PDF text breaks lines in the middle of a sentence. Rejoin a line that ends
# without punctuation when the next one continues in lower case.
_WRAPPED = re.compile(r"(?<![.!?:;\n])[ \t]*\n(?=[a-z])")


@dataclass(frozen=True)
class Judgement:
    """The verdict for one claim and the source text that decided it."""

    verdict: Verdict
    # Probability behind the verdict: entailment, or contradiction when
    # contradicted. For not_found it is the best entailment that was seen.
    confidence: float
    passage: int | None = None
    evidence: str | None = None


@dataclass(frozen=True)
class _Window:
    passage: int
    text: str
    overlap: float


def split_sentences(text: str) -> list[str]:
    """Sentences and lines of a passage, with wrapped PDF lines rejoined."""
    parts = _SENTENCE.split(_WRAPPED.sub(" ", text))
    return [part.strip() for part in parts if len(part.strip()) > 2]


class EntailmentModel:
    """Judges claims against passages. Safe to call from several threads."""

    name = "nli-deberta-v3-xsmall-q8"

    def __init__(self, directory: Path) -> None:
        self._tokenizer, self._session = load_model(directory, ENTAILMENT, max_length=512)
        self._inputs = {item.name for item in self._session.get_inputs()}
        self._lock = Lock()

    def scores(self, pairs: list[tuple[str, str]]) -> list[tuple[float, float]]:
        """(contradiction, entailment) for each (source text, claim) pair."""
        import numpy as np

        # Batch texts of similar length together, so short ones are not padded
        # to the longest passage.
        order = sorted(range(len(pairs)), key=lambda i: len(pairs[i][0]))
        result = [(0.0, 0.0)] * len(pairs)
        for start in range(0, len(order), _BATCH):
            batch = order[start : start + _BATCH]
            with self._lock:
                encoded = self._tokenizer.encode_batch([pairs[i] for i in batch])
                tensors = {
                    "input_ids": np.asarray([e.ids for e in encoded], dtype=np.int64),
                    "attention_mask": np.asarray(
                        [e.attention_mask for e in encoded], dtype=np.int64
                    ),
                    "token_type_ids": np.asarray([e.type_ids for e in encoded], dtype=np.int64),
                }
                logits = np.asarray(
                    self._session.run(
                        None, {k: v for k, v in tensors.items() if k in self._inputs}
                    )[0]
                )
            exp = np.exp(logits - logits.max(axis=1, keepdims=True))
            probabilities = exp / exp.sum(axis=1, keepdims=True)
            for i, row in zip(batch, probabilities, strict=True):
                result[i] = (float(row[_CONTRADICTION]), float(row[_ENTAILMENT]))
        return result

    def judge(
        self,
        claim: str,
        passages: list[str],
        overlap: Callable[[str], float],
        names: list[str] | None = None,
    ) -> Judgement:
        """Verdict for ``claim``. ``overlap`` is the share of its terms in a text.

        ``names`` says which document each passage is from. Answers often name
        it ("187 people completed the Larkspur study") where the sentence that
        proves them does not, and the model rejects a claim that says more than
        its source.
        """
        singles: list[_Window] = []
        doubles: list[_Window] = []
        for index, passage in enumerate(passages):
            sentences = split_sentences(passage)
            singles += [_Window(index, s, overlap(s)) for s in sentences]
            pairs = [f"{a} {b}" for a, b in pairwise(sentences)]
            doubles += [_Window(index, p, overlap(p)) for p in pairs]

        best: tuple[float, _Window | None] = (0.0, None)
        against: tuple[float, _Window | None] = (0.0, None)
        # One sentence settles most true claims. Two-sentence windows, which
        # cost about twice as much, are only read when none does.
        for group in (singles, doubles):
            windows = sorted(group, key=lambda w: -w.overlap)[:MAX_WINDOWS]
            scored = self.scores(
                [
                    (
                        f"{names[w.passage]}: {w.text}" if names and names[w.passage] else w.text,
                        claim,
                    )
                    for w in windows
                ]
            )
            for window, (contradiction, entailment) in zip(windows, scored, strict=True):
                if entailment > best[0]:
                    best = (entailment, window)
                if window.overlap >= CONTRADICTION_MIN_OVERLAP and contradiction > against[0]:
                    against = (contradiction, window)
            if best[1] is not None and best[0] >= SUPPORT_THRESHOLD:
                return Judgement("supported", best[0], best[1].passage, best[1].text)
        if against[1] is not None and against[0] >= CONTRADICTION_THRESHOLD:
            return Judgement("contradicted", against[0], against[1].passage, against[1].text)
        return Judgement("not_found", best[0])


@lru_cache(maxsize=1)
def _load(directory: str) -> EntailmentModel:
    return EntailmentModel(Path(directory))


def get_entailment_model() -> EntailmentModel | None:
    """The model chosen by settings, or None when claims are checked by word overlap.

    ``CLAIM_CHECK=auto`` uses the model when its files are installed. Files that
    are present but altered raise an error, in every mode.
    """
    settings = get_settings()
    if settings.claim_check == "lexical":
        return None
    directory = Path(settings.minilm_dir).expanduser() / "entailment"
    if settings.claim_check == "auto" and not directory.is_dir():
        logger.warning(
            "claim_check_degraded",
            reason="entailment model not installed (scripts/fetch_semantic.py)",
            effect="claims are checked by word overlap, which misses negation",
        )
        return None
    return _load(str(directory))
