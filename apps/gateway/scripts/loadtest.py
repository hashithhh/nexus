"""Closed-loop load test against the gateway (or any OpenAI-compatible server).

    python scripts/loadtest.py --url http://127.0.0.1:8080 --requests 24 --concurrency 6

Each of `concurrency` workers sends streaming requests back to back until
`requests` have been sent. Time to first token and tokens per second are
measured on the client, so they include the gateway's own overhead and any
queueing; the gateway's x-gateway-queue-ms header splits queue wait out.
Prints a summary and writes every request to --out as JSON.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from pathlib import Path
from typing import Any

import httpx

PROMPTS = [
    "In two sentences, what does a reverse proxy do?",
    "List three causes of slow database queries.",
    "Explain backpressure in one short paragraph.",
    "What is the difference between latency and throughput?",
]


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return ordered[index]


async def one(client: httpx.AsyncClient, args: argparse.Namespace, n: int) -> dict[str, Any]:
    body = {
        "model": args.model,
        "stream": True,
        "max_tokens": args.max_tokens,
        "messages": [{"role": "user", "content": PROMPTS[n % len(PROMPTS)]}],
    }
    started = time.monotonic()
    record: dict[str, Any] = {"n": n, "status": None, "backend": None}
    first: float | None = None
    tokens = 0
    try:
        async with client.stream("POST", "/v1/chat/completions", json=body) as response:
            record["status"] = response.status_code
            record["backend"] = response.headers.get("x-gateway-backend")
            queue_ms = response.headers.get("x-gateway-queue-ms")
            record["queue_ms"] = float(queue_ms) if queue_ms else None
            if response.status_code != 200:
                await response.aread()
                return record
            async for line in response.aiter_lines():
                if not line.startswith("data:") or line.endswith("[DONE]"):
                    continue
                chunk = json.loads(line[5:])
                if "error" in chunk:
                    record["error"] = chunk["error"]
                    break
                choices = chunk.get("choices") or []
                if choices and (choices[0].get("delta") or {}).get("content"):
                    tokens += 1
                    if first is None:
                        first = time.monotonic()
    except httpx.HTTPError as exc:
        record["error"] = type(exc).__name__
    finished = time.monotonic()
    record["total_ms"] = (finished - started) * 1000
    record["ttft_ms"] = (first - started) * 1000 if first else None
    record["tokens"] = tokens
    if first and tokens > 1 and finished > first:
        record["tokens_per_second"] = (tokens - 1) / (finished - first)
    return record


async def run(args: argparse.Namespace) -> list[dict[str, Any]]:
    headers = {"Authorization": f"Bearer {args.api_key}"} if args.api_key else {}
    queue: asyncio.Queue[int] = asyncio.Queue()
    for n in range(args.requests):
        queue.put_nowait(n)
    results: list[dict[str, Any]] = []

    async with httpx.AsyncClient(
        base_url=args.url, headers=headers, timeout=httpx.Timeout(args.timeout), trust_env=False
    ) as client:

        async def worker() -> None:
            while True:
                try:
                    n = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                results.append(await one(client, args, n))

        await asyncio.gather(*(worker() for _ in range(args.concurrency)))
    return sorted(results, key=lambda r: r["n"])


def summarize(results: list[dict[str, Any]], wall: float) -> dict[str, Any]:
    ok = [r for r in results if r["status"] == 200 and "error" not in r]

    def stat(key: str) -> dict[str, float | None]:
        values = [r[key] for r in ok if r.get(key) is not None]
        return {
            "p50": percentile(values, 0.5),
            "p95": percentile(values, 0.95),
            "mean": statistics.fmean(values) if values else None,
        }

    by_status: dict[str, int] = {}
    by_backend: dict[str, int] = {}
    for r in results:
        by_status[str(r["status"])] = by_status.get(str(r["status"]), 0) + 1
        if r.get("backend"):
            by_backend[r["backend"]] = by_backend.get(r["backend"], 0) + 1
    return {
        "requests": len(results),
        "succeeded": len(ok),
        "by_status": by_status,
        "by_backend": by_backend,
        "wall_seconds": wall,
        "throughput_tokens_per_second": sum(r["tokens"] for r in ok) / wall if wall else None,
        "queue_ms": stat("queue_ms"),
        "ttft_ms": stat("ttft_ms"),
        "tokens_per_second": stat("tokens_per_second"),
        "total_ms": stat("total_ms"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--model", default="default")
    parser.add_argument("--requests", type=int, default=12)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--max-tokens", type=int, default=64)
    parser.add_argument("--timeout", type=float, default=600)
    parser.add_argument("--api-key", default="")
    parser.add_argument("--out", type=Path, default=Path("loadtest.json"))
    args = parser.parse_args()

    started = time.monotonic()
    results = asyncio.run(run(args))
    summary = summarize(results, time.monotonic() - started)
    args.out.write_text(json.dumps({"summary": summary, "requests": results}, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
