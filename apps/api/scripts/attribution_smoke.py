"""Run through check_attribution.sh, which creates a disposable database."""

import asyncio
import hashlib
import json
import os
import sys
import uuid
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import httpx
from sqlalchemy import func, select, update

from app.agents.base_agent import BaseAgent
from app.attribution.scheduler import drain_captures
from app.core.config import get_settings
from app.db.session import dispose_engine, get_engine, get_session_factory
from app.main import app
from app.models.attribution import AttributionRun
from app.models.job import Job
from app.models.rag import Document
from app.services.jobs import claim_next, fail, owned_lease, run_one

TURNS = 24


async def completion(self, query, **kwargs):
    await asyncio.sleep(0.1)
    if "query rewriting" in query:
        return "Zephyr solar panel efficiency"
    return "The Zephyr solar panel has an efficiency of 24 percent."


async def check_jobs(client):
    key = str(uuid.uuid4())

    async def submit(data=b"Independent solar research observations"):
        return await client.post(
            "jobs/ingest",
            headers={"Idempotency-Key": key},
            files={"file": ("study.txt", data, "text/plain")},
        )

    a, b = await asyncio.gather(submit(), submit())
    a.raise_for_status()
    b.raise_for_status()
    assert a.json()["id"] == b.json()["id"]
    assert (await submit(b"Different bytes")).status_code == 409
    url = "jobs/" + a.json()["id"]
    factory = get_session_factory()
    async with factory() as db:
        stale = await claim_next(db)
        assert stale is not None
        # Simulate a crash after claim, before publication.
        await db.execute(update(Job).where(Job.id == stale.job_id).values(available_at=func.now()))
        await db.commit()
    async with factory() as db:
        replacement = await claim_next(db)
        assert (
            replacement and replacement.job_id == stale.job_id and replacement.lease != stale.lease
        )
        assert await owned_lease(db, stale) is None
        await fail(db, replacement, "TestFailure")
    assert (await client.get(url)).json()["state"] == "queued"
    async with factory() as db:
        await db.execute(
            update(Job)
            .where(Job.id == stale.job_id)
            .values(available_at=func.now(), attempts=get_settings().job_max_attempts)
        )
        await db.commit()
    assert not await run_one()
    assert (await client.get(url)).json()["state"] == "dead"
    (await client.post(url + "/retry")).raise_for_status()
    assert await run_one()
    done = (await client.get(url)).json()
    assert done["state"] == "completed" and done["document_id"]
    async with factory() as db:
        assert (await db.get(Job, stale.job_id)).payload is None
    assert (await client.post(url + "/retry")).status_code == 409
    key = str(uuid.uuid4())
    pending = await submit(b"Cancelled document for the failure drill")
    async with factory() as db:
        claim = await claim_next(db)
        assert claim
    cancelled = await client.post("jobs/" + pending.json()["id"] + "/cancel")
    assert cancelled.json()["state"] == "cancelled"
    async with factory() as db:
        assert await owned_lease(db, claim) is None
    history = (await client.get(url + "/events")).json()
    assert [e["event"] for e in history["events"]] == [
        "submitted",
        "claimed",
        "reclaimed",
        "retry_scheduled",
        "dead",
        "retried",
        "claimed",
        "completed",
    ]
    assert history["events"][3]["error_code"] == "TestFailure"
    assert not history["truncated"]
    other = await client.post(
        "auth/register",
        json={
            "email": "other@example.com",
            "password": "OtherSmoke-123",
            "full_name": "Other Tester",
        },
    )
    other.raise_for_status()
    assert (
        await client.get(
            url + "/events", headers={"authorization": "Bearer " + other.json()["access_token"]}
        )
    ).status_code == 404
    key = str(uuid.uuid4())
    content = b"Disposable crash recovery drill"
    pending = await submit(content)
    pending.raise_for_status()
    job_id = pending.json()["id"]
    async with factory() as db:
        await db.execute(update(Job).where(Job.id == uuid.UUID(job_id)).values(state="cancelled"))
        await db.rollback()
    # Let a separate process commit its lease, then terminate it before ingestion.
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        """
import asyncio
from app.db.session import get_session_factory
from app.services.jobs import claim_next

async def hold():
    async with get_session_factory()() as db:
        claim = await claim_next(db)
        print("LEASE", claim.job_id, flush=True)
        await asyncio.sleep(60)
asyncio.run(hold())
""",
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(30):
            while line := await child.stdout.readline():
                if line.startswith(b"LEASE "):
                    assert line.decode().strip() == "LEASE " + job_id
                    break
            else:
                raise RuntimeError("Worker exited before claiming the drill job")
    finally:
        if child.returncode is None:
            child.kill()
        await child.wait()
    assert not await run_one(), "lease was still active"
    async with asyncio.timeout(15):
        while not await run_one():
            await asyncio.sleep(0.2)
    timeline = (await client.get(f"jobs/{job_id}/events")).json()["events"]
    assert [e["event"] for e in timeline] == ["submitted", "claimed", "reclaimed", "completed"]
    assert [e["attempt"] for e in timeline] == [0, 1, 2, 2]
    assert all(
        set(e) == {"event", "state", "attempt", "error_code", "occurred_at"} for e in timeline
    )
    async with factory() as db:
        assert (
            await db.scalar(
                select(func.count())
                .select_from(Document)
                .where(Document.checksum == hashlib.sha256(content).hexdigest())
            )
            == 1
        )
    elapsed = (
        datetime.fromisoformat(timeline[-1]["occurred_at"])
        - datetime.fromisoformat(timeline[1]["occurred_at"])
    ).total_seconds()
    if report := os.getenv("RECOVERY_REPORT"):
        Path(report).write_text(
            json.dumps(
                {
                    "lease_seconds": get_settings().job_lease_seconds,
                    "claim_to_completion_seconds": elapsed,
                    "documents": 1,
                    "events": timeline,
                },
                indent=2,
            )
            + "\n"
        )
    if summary := os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a") as output:
            output.write(
                f"### PostgreSQL worker recovery\n\nKilled the first claimant. "
                f"The replacement published one document on attempt 2. "
                f"Claim to completion took {elapsed:.3f} s with a "
                f"{get_settings().job_lease_seconds} s test lease.\n"
            )
    print(f"Crash recovery passed: claimed → reclaimed → completed in {elapsed:.3f}s, 1 document.")
    print(
        "Concurrent admission, lease recovery, fencing, dead-letter retry and cancellation passed."
    )


async def main():
    if get_settings().env != "test":
        raise RuntimeError("Run scripts/check_attribution.sh against a disposable database")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test/api/v1/") as client:
        registration = await client.post(
            "auth/register",
            json={
                "email": "smoke@example.com",
                "password": "LocalSmoke-123",
                "full_name": "Local Tester",
            },
        )
        registration.raise_for_status()
        client.headers["authorization"] = "Bearer " + registration.json()["access_token"]
        await check_jobs(client)
        upload = await client.post(
            "documents/upload",
            files={
                "file": (
                    "zephyr.txt",
                    b"The Zephyr solar panel has an efficiency of 24 percent.",
                    "text/plain",
                )
            },
        )
        upload.raise_for_status()
        payload = {"query": "What is the Zephyr solar panel efficiency in my document?"}
        with patch.object(BaseAgent, "_call_llm", completion):
            responses = await asyncio.wait_for(
                asyncio.gather(*(client.post("agents/query", json=payload) for _ in range(TURNS))),
                timeout=30,
            )
        for response in responses:
            response.raise_for_status()
        await drain_captures()

        async def consume():
            while await run_one():
                pass

        await asyncio.gather(consume(), consume())
        message_ids = [uuid.UUID(r.json()["message_id"]) for r in responses]
        async with get_session_factory()() as db:
            measured = await db.scalar(
                select(func.count(func.distinct(AttributionRun.message_id))).where(
                    AttributionRun.message_id.in_(message_ids),
                    AttributionRun.status == "completed",
                )
            )
        if measured != TURNS:
            raise RuntimeError(f"{measured} of {TURNS} turns measured")
    pool = get_engine().pool
    if pool.checkedout():
        raise RuntimeError(pool.status())
    print(f"{TURNS} turns measured. {pool.status()}")
    await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
