# Architecture

> Current as of 2026-12-22 · [Operations](OPERATIONS.md) · [Evidence](EVIDENCE.md) · [SSE protocol](SSE_PROTOCOL.md) · [Deployment](DEPLOYMENT.md) · [Helm chart](../deploy/helm/nexus/README.md)

Nexus answers questions about documents you upload and shows, claim by claim,
whether the documents support it, seem to contradict it, or do not settle it.

## Goals

- **Checkable answers.** Every claim in an answer gets a verdict against the
  passages retrieved for it, with the sentence and page that decided it.
- **Runs on local models.** Answers can come from Ollama or llama.cpp through
  the model gateway, as well as from OpenAI or Anthropic.
- **Measured, not asserted.** Retrieval, refusals and the evidence checker are
  gated in CI; throughput, failover and autoscaling are measured and recorded
  in [EVIDENCE.md](EVIDENCE.md).

## Non-goals

- **Not an agent framework.** One research agent, one retrieval pipeline, and
  direct provider calls over `httpx`. No LangChain/LangGraph, no plugin
  system, no workflow builder.
- **Not multi-tenant.** One deployment serves accounts that are isolated by
  `owner_id`. There is no team sharing (removed 2026-12-19) and no isolation
  boundary strong enough for untrusted tenants.

## System context

```
 Browser
    │ HTTPS · JWT
    ▼
 Next.js web client (apps/web)
 chat · knowledge · activity · settings
    │ REST + SSE (/api/v1)
    ▼
 FastAPI (apps/api) ──────────────────────────────┐
 auth · sessions · documents · agents ·           │ OpenAI-compatible
 attribution · jobs · admin                       │ /v1/chat/completions
    │                    │                        ▼
    │                    │            Model gateway (apps/gateway)
    │                    │            queues · health · routing · fallback
    │                    │                        │
    │                    │              Ollama    llama.cpp    (or OpenAI /
    │                    │                                      Anthropic direct)
    ▼                    ▼
 PostgreSQL + pgvector   Redis
 system of record:       cache and rate-limit
 rows, vectors, jobs     counters only
    ▲
    │ claim leased jobs
 Job workers (python -m app.services.jobs)
 ingestion · attribution analysis
```

Only FastAPI and its workers talk to PostgreSQL and Redis. The gateway is
stateless and never touches either.

## Request path

1. `POST /api/v1/agents/query/stream` (or the synchronous `/agents/query`)
   hands the query to `ManagerAgent`, which runs every query on
   `ResearchAgent`.
2. `ContextRetriever` (`app/rag/retrieval/context.py`) gathers recent
   conversation history, then documents. It searches the user's own words, and
   for a follow-up also one rewrite that makes sense on its own. Each search
   uses vectors and BM25, merges them with reciprocal rank fusion, optionally
   reranks, and passes through a confidence gate.
3. `build_grounded_prompt` builds the prompt. A document-scoped question with
   nothing retrieved gets a fixed refusal rather than a guess.
4. `base_agent.resolve_llm_provider()` picks the provider: explicit
   `LLM_PROVIDER`, else the model-name prefix, else the one configured key.
   With `LLM_PROVIDER=gateway` every completion goes through the gateway.
5. Each stage emits an SSE v2 event (`agent_start`, `tool_call`, `tool_result`,
   `citation`, `agent_finish`, …; see `docs/SSE_PROTOCOL.md`). With
   `STREAM_REPLAY_SECONDS` set and Redis caching enabled, a completed answer
   can be recovered after a dropped stream; the default (0) disables this.
6. After the answer is saved, attribution is scheduled off the request path
   (below).

## Background work

| Work | Where it runs | Why there |
| --- | --- | --- |
| Uploads (`POST /jobs/ingest`) | Job workers | The API reads the text and queues the rest, so a large document does not hold a request open. The web app checks the job until the document is ready. |
| Attribution analysis | Job workers | Scoring every claim against every chunk is the slowest step and only observes the answer. |
| Attribution capture | `asyncio` task in the API process | Snapshotting the answer and its retrieval is cheap; it then enqueues the analysis job. |

Jobs live in the `jobs` table. A worker claims one with
`FOR UPDATE SKIP LOCKED`, renews its lease (`job_lease_seconds`) while it works, and commits
the result and the terminal state together. Failures retry with jittered
backoff up to `job_max_attempts`; a worker that dies loses its lease, and
another worker reclaims the job. Per-account admission (`admit()`) locks the
account row `FOR NO KEY UPDATE` and caps outstanding jobs at
`job_owner_limit`. The lock mode matters: see
[EVIDENCE.md](EVIDENCE.md#kubernetes-and-keda).

Background work swallows its own failures. A turn must never get slower, or
fail, because of work that only observes it.

## Modules

| Module | Responsibility |
| --- | --- |
| `app/core` | settings (fail fast on bad config), logging, tracing, metrics, security, rate limiting, cache |
| `app/api/routers` | `auth`, `agents`, `documents`, `sessions`, `attribution`, `jobs`, `admin`, `health` |
| `app/agents` | `ManagerAgent`, `ResearchAgent`, provider resolution and calls, resilience (deadlines, breakers) |
| `app/rag` | extraction with PDF page positions, section-aware chunking, embeddings, hybrid retrieval, context assembly, optional Lodestone vector backend |
| `app/attribution` | claim splitting, a verdict and quoted evidence per claim ([ADR-0008](adr/0008-entailment-claim-check.md)), necessity/sufficiency per chunk ([ADR-0004](adr/0004-causal-attribution.md)) |
| `app/services/jobs.py` | durable job queue and the worker entry point |
| `apps/gateway` | model gateway: per-backend admission, health probes, least-expected-latency routing, fallback before the first token |
| `apps/api/evals` | quality gate over a fixed question set |

## Evidence checking

A background worker splits an answer into claims and checks each one against
the passages the model was given.

1. **Verdict** (`app/attribution/entailment.py`). A small entailment model on
   the CPU reads the claim beside each passage sentence, then beside each pair
   of neighbouring sentences. The claim is *supported*, *contradicted* or *not
   found*. A claim is never supported if one of its numbers is missing from the
   passages. The deciding sentence and its PDF page are stored with the claim.
2. **Contribution** (`app/attribution/engine.py`). Word overlap, weighted
   towards names and figures, and embedding similarity show which passages
   matter to the claim. *Necessity* is how much the score drops without a
   passage. *Sufficiency* is how much it supports alone.

Without the model files, the contribution score also gives the verdict, and it
cannot detect contradictions. Each claim stores which method checked it.

## Data ownership

- **PostgreSQL** is the system of record, and the only one: users, sessions,
  messages, documents, chunks, vectors (pgvector `vector(384)` with an HNSW
  cosine index), attribution runs, jobs and their events, audit records.
- **Redis** holds the shared embedding cache and rate-limit counters. Losing
  it costs speed, not data; both fail open behind circuit breakers.
- **Lodestone** (optional, `VECTOR_BACKEND=lodestone`) mirrors chunk vectors
  for search. Hits are looked up and filtered in Postgres, and
  `scripts/sync_lodestone.py` rebuilds it from Postgres.

## Deployment shapes

| Shape | How |
| --- | --- |
| Single host | `docker compose up` (web, API, Postgres, Redis) |
| Local models | add `docker-compose.gateway.yml` (gateway, Ollama, llama.cpp) |
| TLS | add `docker-compose.prod.yml` (Caddy) |
| Kubernetes | `deploy/helm/nexus`: API, KEDA-scaled workers (zero when idle), gateway, web, migration Job |

## Tenancy and security

- Every row is scoped by `owner_id`; every authenticated route resolves the
  current user from a JWT and filters by it. The `workspaces` tables and
  `workspace_id` columns are an unused scaffold since 2026-12-19.
- Access tokens are short-lived. Refresh tokens are single-use: each refresh consumes the
  presented token atomically and issues a new one in the same session family. Replaying a
  used token after a 30-second grace window revokes the whole family, and logout ends the
  family too (`app/core/token_revocation.py`).
- Passwords are bcrypt-hashed. Credential endpoints are rate limited.
- Security-relevant actions are written to an append-only audit log.
- Secrets are never logged.
- Local models verify a pinned hash before loading, and ONNX Runtime's usage reporting to
  Microsoft, on by default in its official builds, is turned off (`app/model_assets.py`).
