"""Exercise an already-running local Qwen review stack with synthetic accounts."""

import asyncio
import json
import time
import uuid
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:18004/api/v1/"
SAMPLE = Path(__file__).resolve().parents[3] / "docs/demo/Zephyr.txt"


async def prepare(client):
    result = await client.post(
        "auth/register",
        json={"email": f"probe-{uuid.uuid4()}@example.com", "password": str(uuid.uuid4()) + "Aa1!"},
    )
    result.raise_for_status()
    auth = {"Authorization": "Bearer " + result.json()["access_token"]}
    upload = await client.post(
        "documents/upload",
        headers=auth,
        files={"file": (SAMPLE.name, SAMPLE.read_bytes(), "text/plain")},
    )
    upload.raise_for_status()
    return auth


async def measure(client, auth):
    start = time.monotonic()
    async with client.stream(
        "POST",
        "agents/query/stream",
        headers=auth,
        json={
            "query": "What efficiency did the south field trial measure according to my Zephyr document? Answer in one sentence.",
            "temperature": 0,
            "max_tokens": 128,
        },
    ) as response:
        response.raise_for_status()
        first = None
        parts = []
        done = False
        message = None
        async for line in response.aiter_lines():
            if not line.startswith("data: "):
                continue
            event = json.loads(line[6:])
            message = event["message_id"]
            if event["type"] == "error":
                raise RuntimeError(event["payload"].get("code", "stream error"))
            if event["type"] == "delta":
                if first is None:
                    first = round(time.monotonic() - start, 3)
                parts.append(event["payload"]["text"])
            if event["type"] == "done":
                done = True
    duration = round(time.monotonic() - start, 3)
    if not done or "24" not in "".join(parts):
        raise RuntimeError("Incomplete or unexpected answer")
    for _ in range(50):
        trace = await client.get(f"attribution/{message}", headers=auth)
        if trace.status_code == 200 and trace.json()["claims"]:
            break
        await asyncio.sleep(0.25)
    else:
        raise RuntimeError("No completed evidence analysis")
    return {
        "first_answer_seconds": first,
        "turn_seconds": duration,
        "claim_count": len(trace.json()["claims"]),
    }


async def main():
    async with httpx.AsyncClient(base_url=BASE, timeout=150, trust_env=False) as client:
        accounts = [await prepare(client) for _ in range(5)]
        warmup = await measure(client, accounts[0])
        results = await asyncio.gather(*(measure(client, auth) for auth in accounts[1:]))
        print(json.dumps({"warmup": warmup, "concurrent": results}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
