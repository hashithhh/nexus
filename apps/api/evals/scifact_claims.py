"""Claim verdicts on SciFact: real claims, real abstracts, expert labels.

    python -m evals.scifact_claims --data ~/.cache/nexus/scifact/data --split dev \
        --check entailment --out ../../docs/evidence/quality/scifact-claims.json

SciFact (Wadden et al., 2020) pairs scientific claims with paper abstracts that
support them, contradict them, or do not settle them. The thresholds in
app/attribution/entailment.py were chosen on a sample of the train split. The
dev split is the test.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

LABELS = {"SUPPORT": "supported", "CONTRADICT": "contradicted"}


def load(directory: Path, split: str) -> list[tuple[str, str, str, str]]:
    """(claim, title, abstract, expected verdict) for each claim and cited abstract."""
    lines = (directory / "corpus.jsonl").read_text().splitlines()
    papers = {d["doc_id"]: d for d in map(json.loads, lines)}
    cases = []
    for line in (directory / f"claims_{split}.jsonl").read_text().splitlines():
        claim = json.loads(line)
        for doc_id in claim["cited_doc_ids"]:
            evidence = claim["evidence"].get(str(doc_id))
            label = LABELS[evidence[0]["label"]] if evidence else "not_found"
            paper = papers[doc_id]
            cases.append((claim["claim"], paper["title"], "\n".join(paper["abstract"]), label))
    return cases


async def run(cases: list[tuple[str, str, str, str]]) -> dict[str, Any]:
    from app.attribution.claims import Claim
    from app.attribution.engine import CausalAttributionEngine
    from app.models.attribution import AttributionRetrieval

    engine = CausalAttributionEngine(None)  # type: ignore[arg-type]
    confusion: dict[str, Counter[str]] = {
        label: Counter() for label in (*LABELS.values(), "not_found")
    }
    started = time.monotonic()
    for text, title, abstract, expected in cases:
        # Each entry is one claim already, so do not split it again.
        claim = Claim(0, text, 0, len(text))
        engine.decomposer.decompose = lambda _, claim=claim: [claim]  # type: ignore[method-assign]
        passages = [AttributionRetrieval(id=uuid.uuid4(), content=abstract, heading=title)]
        (scored,) = await engine.score(text, passages)
        confusion[expected][scored.judgement.verdict] += 1
    accepted = sum(counts["supported"] for counts in confusion.values())
    return {
        "cases": len(cases),
        "expected_to_verdict": {k: dict(v) for k, v in confusion.items()},
        "true_accepted": confusion["supported"]["supported"] / confusion["supported"].total(),
        "contradicted_claims_accepted": confusion["contradicted"]["supported"]
        / confusion["contradicted"].total(),
        "unsettled_claims_accepted": confusion["not_found"]["supported"]
        / confusion["not_found"].total(),
        "accepted_that_are_true": confusion["supported"]["supported"] / accepted,
        "seconds_per_claim": round((time.monotonic() - started) / len(cases), 3),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--split", choices=("train", "dev"), default="dev")
    parser.add_argument("--check", choices=("lexical", "entailment"), required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    os.environ.update(
        ENV="test",
        JWT_SECRET="scifact-evaluation-not-for-production-use",
        CACHE_ENABLED="false",
        EMBEDDING_PROVIDER="minilm",
        CLAIM_CHECK=args.check,
    )
    claims_file = args.data / f"claims_{args.split}.jsonl"
    report = {
        "dataset": f"SciFact {args.split}",
        "claims_sha256": hashlib.sha256(claims_file.read_bytes()).hexdigest(),
        "claim_check": args.check,
        **asyncio.run(run(load(args.data, args.split))),
    }
    if args.out:
        args.out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
