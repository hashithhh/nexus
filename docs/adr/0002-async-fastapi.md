# ADR-0002: Async-first FastAPI with Pydantic v2

Date: 2026-06-22
Status: Accepted

## Context
Agents call multiple LLM providers and I/O-bound databases concurrently. A
sync framework would force thread-pool workarounds.

## Decision
- FastAPI as the HTTP layer.
- All I/O uses async drivers: `asyncpg` (Postgres), `redis.asyncio`, `weaviate`
  async client, `httpx` for LLM calls.
- Pydantic v2 for all schemas; `model_config = ConfigDict(from_attributes=True)`
  for ORM serialization.
- SQLAlchemy 2.x async ORM with `Mapped[...]` declarations.

## Consequences
- High concurrency with low memory footprint.
- Developers must avoid blocking calls inside coroutines (use `run_in_executor`).
