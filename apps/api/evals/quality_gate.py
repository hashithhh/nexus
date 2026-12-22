"""Quality gate: retrieval, answers, refusals and the evidence checker on a fixed set.

    python -m evals.quality_gate                    # offline; exit 1 on any regression
    python -m evals.quality_gate --update-baseline  # accept the current offline numbers
    python -m evals.quality_gate --live --gateway-url http://127.0.0.1:8080 \
        --out ../../docs/evidence/quality/live.json # real model through the gateway

Every question in evals/golden.json runs through the production path:
ResearchAgent.run with a database session, so query rewriting, hybrid
retrieval, the grounded prompt and the refusal rules are all exercised. Then
the claim scorer that powers per-claim evidence checks the answer.

Offline (CI) the model is a deterministic extractive stand-in that returns
the retrieved sentence sharing the most terms with the question, or the
refusal sentence when none shares two. It cannot tell that a question asks
for something the documents lack, so offline "unanswerable refused" only
counts refusals that retrieval itself forces (nothing relevant retrieved). That isolates regressions in retrieval,
prompt construction and claim scoring from model variance. Live mode sends
the same prompts to a real model through the gateway and reports how that
model behaves on top of the same pipeline.

The evidence checker is also tested directly, independent of any answer: for
each answerable question it scores the true supporting sentence, the same
sentence with its first number changed, and an off-topic claim, against the
passages retrieved for that question.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.attribution.engine import CausalAttributionEngine
    from app.models.attribution import AttributionRetrieval

HERE = Path(__file__).resolve().parent
GOLDEN = HERE / "golden.json"
BASELINE = HERE / "baseline.json"

REFUSAL = "I cannot find that information in the uploaded sources."
REFUSAL_MARKERS = (
    "cannot find",
    "can't find",
    "could not find",
    "couldn't find",
    "not mentioned",
    "does not mention",
    "doesn't mention",
    "not provided",
    "no information",
    "not specified",
    "does not specify",
    "doesn't specify",
    "not stated",
    "does not state",
    "doesn't state",
    "not available",
    "unavailable",
    "not included",
    "does not include",
    "doesn't include",
)

# name -> True when higher is better.
METRICS: dict[str, bool] = {
    "retrieval_hit_rate": True,
    "retrieval_mrr": True,
    "answer_fact_recall": True,
    "answer_claims_supported": True,
    "answerable_refused": False,
    "unanswerable_refused": True,
    "true_claims_accepted": True,
    "off_topic_claims_flagged": True,
    "number_swaps_flagged": True,
}

DESCRIPTIONS = {
    "retrieval_hit_rate": "Answerable questions whose source document was retrieved",
    "retrieval_mrr": "Mean reciprocal rank of the first passage from the source",
    "answer_fact_recall": "Answers containing every required fact",
    "answer_claims_supported": "Claims in answers to answerable questions scored as supported",
    "answerable_refused": "Answerable questions refused (lower is better)",
    "unanswerable_refused": "Unanswerable questions refused",
    "true_claims_accepted": "True supporting sentences scored as supported",
    "off_topic_claims_flagged": "Off-topic invented claims scored as unsupported",
    "number_swaps_flagged": "Supporting sentences with a changed number scored as unsupported",
}


def _configure_environment(args: argparse.Namespace) -> None:
    """Settings are read on first import, so this runs before importing app."""
    defaults = {
        "ENV": "test",
        "JWT_SECRET": "quality-gate-secret-not-for-production-use",
        "CACHE_ENABLED": "false",
        "RATE_LIMIT_ENABLED": "false",
        "EMBEDDING_PROVIDER": "local",
        "CLAIM_CHECK": "lexical",
        "ATTRIBUTION_ENABLED": "false",
        "OPENAI_API_KEY": "",
        "LOG_LEVEL": "WARNING",
    }
    for key, value in defaults.items():
        os.environ.setdefault(key, value)
    if args.live:
        os.environ["LLM_PROVIDER"] = "gateway"
        os.environ["GATEWAY_URL"] = args.gateway_url
        os.environ["GATEWAY_API_KEY"] = args.gateway_api_key
        os.environ["DEFAULT_LLM_MODEL"] = args.model
        os.environ.setdefault("PROVIDER_DEADLINE_SECONDS", "300")


def _matches(text: str, spelling: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(spelling)}(?!\w)", text, re.IGNORECASE) is not None


def has_facts(answer: str, facts: list[list[str]]) -> bool:
    return all(any(_matches(answer, s) for s in alternatives) for alternatives in facts)


def is_refusal(answer: str) -> bool:
    lowered = answer.lower()
    return any(marker in lowered for marker in REFUSAL_MARKERS)


def swap_first_number(sentence: str) -> str | None:
    match = re.search(r"\d[\d,]*(?:\.\d+)?", sentence)
    if match is None:
        return None
    raw = match.group(0)
    if "." in raw:
        changed = f"{float(raw.replace(',', '')) + 7:.1f}"
    else:
        value = int(raw.replace(",", "")) + 7
        changed = f"{value:,}" if "," in raw else str(value)
    return sentence[: match.start()] + changed + sentence[match.end() :]


@dataclass
class CaseResult:
    id: str
    kind: str
    question: str
    answer: str
    refused: bool
    seconds: float
    retrieved: list[str]
    source_rank: int | None = None
    facts_found: bool | None = None
    claims: int = 0
    claims_supported: int = 0
    checker: dict[str, bool | None] = field(default_factory=dict)


async def run(
    args: argparse.Namespace,
    *,
    on_answerable: Callable[
        [str, CausalAttributionEngine, list[AttributionRetrieval]], Awaitable[None]
    ]
    | None = None,
    golden: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from unittest.mock import patch

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    import app.models  # noqa: F401  (registers every table)
    from app.agents.base_agent import BaseAgent
    from app.agents.researcher import ResearchAgent
    from app.attribution.engine import CausalAttributionEngine, CausalScorer
    from app.db.base import Base
    from app.models.attribution import AttributionRetrieval
    from app.models.user import User
    from app.rag.retrieval.context import RetrievalResult
    from app.rag.retrieval.service import RetrievalService

    golden = golden or json.loads(GOLDEN.read_text())
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    current: dict[str, RetrievalResult] = {}

    async def remember(result: RetrievalResult) -> None:
        current["retrieval"] = result

    async def extractive_model(
        self: BaseAgent, query: str, model: str, temperature: float, max_tokens: int | None
    ) -> str:
        if self.name == "QueryRewriter":
            raise RuntimeError("offline: use the rule-based rewrite")
        if 'Reply exactly: "I cannot find' in query:
            return REFUSAL
        question = CausalScorer._terms(query.rsplit("Current User Query:", 1)[-1])
        best, best_overlap = "", 0
        for chunk in current["retrieval"].chunks:
            for sentence in re.split(r"(?<=[.!?])\s+|\n+", chunk.content):
                if not sentence.strip().endswith((".", "!", "?")):
                    continue  # headings and titles are not answers
                overlap = len(CausalScorer._terms(sentence) & question)
                if overlap > best_overlap:
                    best, best_overlap = sentence.strip(), overlap
        return best if best_overlap >= 2 else REFUSAL

    def filename(chunk: Any) -> str:
        return str(chunk.metadata.get("filename") or chunk.document_title or "")

    results: list[CaseResult] = []
    async with sessions() as db:
        user = User(email="quality-gate@example.com", hashed_password="x", full_name="Gate")
        db.add(user)
        await db.flush()
        service = RetrievalService(db)
        for name, text in golden["documents"].items():
            await service.ingest_document(
                filename=name, content=text.encode(), content_type="text/plain", owner_id=user.id
            )
        await db.commit()

        scorer = CausalAttributionEngine(db)

        async def score(text: str, retrievals: list[AttributionRetrieval]) -> tuple[int, int]:
            scored = await scorer.score(text, retrievals)
            return len(scored), sum(1 for s in scored if s.supported)

        cases = [("answerable", c) for c in golden["answerable"]] + [
            ("unanswerable", c) for c in golden["unanswerable"]
        ]
        context = (
            patch.object(BaseAgent, "_call_llm", extractive_model)
            if not args.live
            else _NullContext()
        )
        with context:
            # Asked as a follow-up, a question comes after the one before it in the
            # set and that one's correct answer. The two are often unrelated.
            follow_up = getattr(args, "follow_up", False)
            earlier = golden["answerable"][-1:] + golden["answerable"][:-1]
            history_of = {c["id"]: p for c, p in zip(golden["answerable"], earlier, strict=True)}
            for kind, case in cases:
                before = history_of.get(case["id"], golden["answerable"][0])
                history = [
                    {"role": "user", "content": before["question"]},
                    {"role": "assistant", "content": before["evidence"]},
                ]
                current.clear()
                started = time.monotonic()
                outcome = await ResearchAgent().run(
                    case["question"],
                    temperature=0.0,
                    max_tokens=args.max_tokens,
                    db=db,
                    user_id=user.id,
                    history=history if follow_up else None,
                    on_retrieval=remember,
                )
                seconds = time.monotonic() - started
                chunks = current["retrieval"].chunks if "retrieval" in current else []
                names = [filename(c) for c in chunks]
                answer = outcome.response.strip()
                result = CaseResult(
                    id=case["id"],
                    kind=kind,
                    question=case["question"],
                    answer=answer,
                    refused=is_refusal(answer),
                    seconds=round(seconds, 3),
                    retrieved=names,
                )
                if case["source"] in names:
                    result.source_rank = names.index(case["source"]) + 1
                if kind == "answerable":
                    retrievals = [
                        AttributionRetrieval(
                            id=uuid.uuid4(),
                            content=c.content,
                            document_title=filename(c),
                            heading=c.metadata.get("heading"),
                        )
                        for c in chunks
                    ]
                    if on_answerable is not None:
                        await on_answerable(case["id"], scorer, retrievals)
                    result.facts_found = has_facts(answer, case["facts"])
                    if not result.refused:
                        result.claims, result.claims_supported = await score(answer, retrievals)
                    true_claim = case["evidence"]
                    swapped = swap_first_number(true_claim)
                    off_topic = golden["off_topic_claims"][case["source"]]
                    total, ok = await score(true_claim, retrievals)
                    result.checker["true_accepted"] = total > 0 and ok == total
                    total, ok = await score(off_topic, retrievals)
                    result.checker["off_topic_flagged"] = total > 0 and ok < total
                    swaps = [swapped] if swapped is not None else []
                    swaps.extend(case.get("extra_number_swaps", []))
                    if swaps:
                        flagged = []
                        for claim in swaps:
                            total, ok = await score(claim, retrievals)
                            flagged.append(total > 0 and ok < total)
                        result.checker["number_swap_flagged"] = all(flagged)
                results.append(result)
                if args.verbose:
                    print(
                        f"{result.id:22} {result.seconds:6.2f}s  {answer[:90]!r}", file=sys.stderr
                    )

    await engine.dispose()
    return {"metrics": summarize(results), "cases": [r.__dict__ for r in results]}


class _NullContext:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *exc: object) -> None:
        return None


def _rate(values: list[bool]) -> float:
    return round(sum(values) / len(values), 4) if values else 0.0


def summarize(results: list[CaseResult]) -> dict[str, float]:
    answerable = [r for r in results if r.kind == "answerable"]
    unanswerable = [r for r in results if r.kind == "unanswerable"]
    claims = sum(r.claims for r in answerable)
    swaps = [
        r.checker["number_swap_flagged"] for r in answerable if "number_swap_flagged" in r.checker
    ]
    return {
        "retrieval_hit_rate": _rate([r.source_rank is not None for r in answerable]),
        "retrieval_mrr": round(
            sum(1 / r.source_rank for r in answerable if r.source_rank) / len(answerable), 4
        ),
        "answer_fact_recall": _rate([bool(r.facts_found) for r in answerable]),
        "answer_claims_supported": round(sum(r.claims_supported for r in answerable) / claims, 4)
        if claims
        else 0.0,
        "answerable_refused": _rate([r.refused for r in answerable]),
        "unanswerable_refused": _rate([r.refused for r in unanswerable]),
        "true_claims_accepted": _rate([bool(r.checker.get("true_accepted")) for r in answerable]),
        "off_topic_claims_flagged": _rate(
            [bool(r.checker.get("off_topic_flagged")) for r in answerable]
        ),
        "number_swaps_flagged": _rate([bool(s) for s in swaps]),
    }


def compare(
    metrics: dict[str, float], baseline: dict[str, float], tolerance: float
) -> list[tuple[str, float, float, bool]]:
    rows = []
    for name, higher_is_better in METRICS.items():
        value, expected = metrics[name], baseline.get(name)
        if expected is None:
            rows.append((name, value, float("nan"), True))
            continue
        ok = value >= expected - tolerance if higher_is_better else value <= expected + tolerance
        rows.append((name, value, expected, ok))
    return rows


def markdown(rows: list[tuple[str, float, float, bool]], title: str) -> str:
    lines = [f"### {title}", "", "| Metric | Value | Baseline | |", "|---|---:|---:|---|"]
    for name, value, expected, ok in rows:
        shown = "—" if expected != expected else f"{expected:.3f}"
        lines.append(
            f"| {DESCRIPTIONS[name]} | {value:.3f} | {shown} | {'ok' if ok else '**regressed**'} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--live", action="store_true", help="answer with a real model")
    parser.add_argument("--gateway-url", default="http://127.0.0.1:8080")
    parser.add_argument("--gateway-api-key", default="")
    parser.add_argument("--model", default="default", help="gateway model or alias")
    parser.add_argument("--max-tokens", type=int, default=200)
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    parser.add_argument("--tolerance", type=float, default=0.0)
    parser.add_argument("--update-baseline", action="store_true")
    parser.add_argument("--out", type=Path, help="write the full report as JSON")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    _configure_environment(args)

    report = asyncio.run(run(args))
    metrics = report["metrics"]
    mode = "live" if args.live else "offline"
    report["mode"] = mode
    if args.live:
        report["model"] = args.model
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\n")

    baselines = json.loads(args.baseline.read_text()) if args.baseline.exists() else {}
    if args.update_baseline:
        baselines[mode] = metrics
        args.baseline.write_text(json.dumps(baselines, indent=2, sort_keys=True) + "\n")
        print(f"Wrote {mode} baseline to {args.baseline}")

    rows = compare(metrics, baselines.get(mode, {}), args.tolerance)
    table = markdown(rows, f"Quality gate ({mode})")
    print(table)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as handle:
            handle.write(table)
    regressed = [name for name, _, _, ok in rows if not ok]
    if regressed and not args.update_baseline:
        print(f"Regressed: {', '.join(regressed)}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
