"""Measure fixed claims on the offline gate's passages, without a pass/fail target."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from evals import quality_gate

if TYPE_CHECKING:
    from app.attribution.engine import CausalAttributionEngine
    from app.models.attribution import AttributionRetrieval

PROBES = Path(__file__).with_suffix(".json")


async def run() -> dict[str, Any]:
    from app.core.config import get_settings

    settings = get_settings()
    if settings.embedding_provider not in {"local", "minilm"}:
        raise ValueError("Select an offline embedding provider")

    probes = json.loads(PROBES.read_text())
    results = []
    passages = {}
    counts: dict[str, dict[str, int]] = {}

    async def measure(
        question_id: str, scorer: CausalAttributionEngine, retrievals: list[AttributionRetrieval]
    ) -> None:
        passages[question_id] = [
            {"filename": r.document_title, "content": r.content} for r in retrievals
        ]
        for probe in probes:
            if probe["question_id"] != question_id:
                continue
            (score,) = await scorer.score(probe["claim"], retrievals)
            correct = score.supported == probe["expected_supported"]
            results.append(
                {
                    **probe,
                    "support": score.support,
                    "supported": score.supported,
                    "correct": correct,
                }
            )
            group = counts.setdefault(probe["kind"], {"correct": 0, "incorrect": 0})
            group["correct" if correct else "incorrect"] += 1

    args = argparse.Namespace(live=False, verbose=False, max_tokens=200)
    await quality_gate.run(args, on_answerable=measure)
    if len(results) != len(probes):
        raise ValueError("Every probe must match an answerable golden question")
    return {
        "embedding_provider": settings.embedding_provider,
        "claim_check": settings.claim_check,
        "support_threshold": settings.attribution_support_threshold,
        "probes_sha256": hashlib.sha256(PROBES.read_bytes()).hexdigest(),
        "golden_sha256": hashlib.sha256(quality_gate.GOLDEN.read_bytes()).hexdigest(),
        "counts": counts,
        "passages": passages,
        "results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--embedder", choices=("hash", "minilm"), required=True)
    parser.add_argument("--check", choices=("lexical", "entailment"), default="lexical")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    # Configure both retrieval and scoring before importing the application.
    os.environ.update(
        EMBEDDING_PROVIDER="local" if args.embedder == "hash" else "minilm",
        CLAIM_CHECK=args.check,
        CACHE_ENABLED="false",
        VECTOR_BACKEND="pgvector",
        RAG_RERANKER_ENABLED="false",
    )
    quality_gate._configure_environment(argparse.Namespace(live=False))
    report = asyncio.run(run())
    args.out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["counts"], indent=2))


if __name__ == "__main__":
    main()
