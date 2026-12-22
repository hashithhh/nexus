"""Held-out check of retrieval, answers and claim verdicts on longer documents.

    python -m evals.heldout --set heldout2 --check entailment --out report.json

Each set was committed before the checker it tests was run on it. ``heldout``
has since been used to choose a fix, so only ``heldout2`` still tests that fix.
Longer documents, two of which disagree with each other, are ingested together. Each
question runs through the production path, then five claims about it are judged
twice: against the passages that question retrieved, and against the whole
source document. The second run removes retrieval from the result.

There is no pass mark here. Tuning a model, a threshold or a prompt on these
numbers would spend the set.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import uuid
from collections import Counter, defaultdict
from pathlib import Path
from typing import TYPE_CHECKING, Any

from evals import quality_gate

if TYPE_CHECKING:
    from app.attribution.engine import CausalAttributionEngine
    from app.models.attribution import AttributionRetrieval

HERE = Path(__file__).resolve().parent


def golden(name: str) -> dict[str, Any]:
    """The held-out set in the shape the quality gate runs."""
    data = json.loads((HERE / f"{name}.json").read_text())
    folder = HERE / f"{name}_docs"
    documents = {path.name: path.read_text() for path in sorted(folder.iterdir())}
    # The gate wants an off-topic claim per document. It is not reported here.
    return {**data, "documents": documents, "off_topic_claims": dict.fromkeys(documents, "None.")}


def tally(rows: list[dict[str, Any]], key: str) -> dict[str, Any]:
    true = [r for r in rows if r["expected"] == "supported"]
    false = [r for r in rows if r["expected"] != "supported"]
    by_kind: dict[str, Counter[str]] = defaultdict(Counter)
    for row in rows:
        by_kind[row["kind"]][row[key]] += 1
    accepted = [r for r in rows if r[key] == "supported"]
    return {
        "true_accepted": sum(r[key] == "supported" for r in true),
        "true_total": len(true),
        "false_flagged": sum(r[key] != "supported" for r in false),
        "false_total": len(false),
        "accepted_that_are_true": sum(r["expected"] == "supported" for r in accepted),
        "accepted": len(accepted),
        "exact_verdict": sum(r[key] == r["expected"] for r in rows),
        "by_kind": {kind: dict(counts) for kind, counts in sorted(by_kind.items())},
    }


async def run(args: argparse.Namespace) -> dict[str, Any]:
    from app.core.config import get_settings
    from app.models.attribution import AttributionRetrieval
    from app.rag.ingestion.extractors import document_heading

    data = golden(args.set)
    rows: list[dict[str, Any]] = []
    evidence_found: dict[str, bool] = {}
    context_chars: list[int] = []
    cases = {case["id"]: case for case in data["answerable"]}

    async def verdict(
        scorer: CausalAttributionEngine, claim: str, passages: list[AttributionRetrieval]
    ) -> str:
        (scored,) = await scorer.score(claim, passages)
        return scored.judgement.verdict

    async def measure(
        question_id: str, scorer: CausalAttributionEngine, retrievals: list[AttributionRetrieval]
    ) -> None:
        case = cases[question_id]
        text = " ".join(" ".join(r.content.split()) for r in retrievals)
        evidence_found[question_id] = case["evidence"] in text
        context_chars.append(sum(len(r.content) for r in retrievals))
        document = data["documents"][case["source"]]
        whole = [
            AttributionRetrieval(
                id=uuid.uuid4(),
                content=document,
                document_title=case["source"],
                heading=document_heading(document),
            )
        ]
        for claim in data["claims"]:
            if claim["question_id"] == question_id:
                rows.append(
                    {
                        "question_id": question_id,
                        "kind": claim["kind"],
                        "claim": claim["claim"],
                        "expected": claim["verdict"],
                        "retrieved": await verdict(scorer, claim["claim"], retrievals),
                        "whole_document": await verdict(scorer, claim["claim"], whole),
                    }
                )

    report = await quality_gate.run(args, on_answerable=measure, golden=data)
    if len(rows) != len(data["claims"]):
        raise ValueError("Every claim must match an answerable question")
    settings = get_settings()
    metrics = report["metrics"]
    answerable = [case for case in report["cases"] if case["kind"] == "answerable"]
    return {
        "mode": "live" if args.live else "offline",
        "follow_up": args.follow_up,
        "embedder": args.embedder,
        "claim_check": args.check,
        "context_token_budget": settings.rag_context_token_budget,
        "compression_token_budget": settings.rag_compression_token_budget,
        "heldout_sha256": hashlib.sha256((HERE / f"{args.set}.json").read_bytes()).hexdigest(),
        "retrieval": {
            "source_retrieved": metrics["retrieval_hit_rate"],
            "mean_reciprocal_rank": metrics["retrieval_mrr"],
            "evidence_sentence_in_context": sum(evidence_found.values()),
            "questions": len(evidence_found),
            "mean_context_chars": round(sum(context_chars) / len(context_chars)),
        },
        "answers": {
            "facts_found": metrics["answer_fact_recall"],
            "answerable_refused": metrics["answerable_refused"],
            "unanswerable_refused": metrics["unanswerable_refused"],
            "claims_in_answers": sum(c["claims"] for c in answerable),
            "claims_in_answers_supported": sum(c["claims_supported"] for c in answerable),
        },
        "claims_against_retrieved_passages": tally(rows, "retrieved"),
        "claims_against_whole_document": tally(rows, "whole_document"),
        "claims": rows,
        "cases": report["cases"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--set", choices=("heldout", "heldout2"), default="heldout2")
    parser.add_argument("--embedder", choices=("hash", "minilm"), default="minilm")
    parser.add_argument("--check", choices=("lexical", "entailment"), default="entailment")
    parser.add_argument("--live", action="store_true", help="answer with a real model")
    parser.add_argument("--follow-up", action="store_true", help="ask after another question")
    parser.add_argument("--gateway-url", default="http://127.0.0.1:8080")
    parser.add_argument("--gateway-api-key", default="")
    parser.add_argument("--model", default="default")
    parser.add_argument("--max-tokens", type=int, default=200)
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    os.environ.update(
        EMBEDDING_PROVIDER="local" if args.embedder == "hash" else "minilm",
        CLAIM_CHECK=args.check,
        VECTOR_BACKEND="pgvector",
    )
    quality_gate._configure_environment(args)
    report = asyncio.run(run(args))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k not in ("claims", "cases")}, indent=2))


if __name__ == "__main__":
    main()
