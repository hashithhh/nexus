# Architecture

## Goals
- **Autonomous**: agents plan, delegate, execute, and self-correct over long horizons.
- **Observable**: every decision, tool call, and token is traceable.
- **Composable**: agents, memory stores, and retrievers are pluggable.
- **Enterprise-grade**: auth, RBAC, multi-tenancy, audit, and governance built-in.

## Non-goals

Stated here so that scope arguments have somewhere to land:

- **Not a general agent framework competitor.** The differentiator is
  verifiability, not orchestration breadth. This tree deliberately contains no
  orchestration framework (see `app/agents/` — provider calls go out over
  `httpx` directly), no plugin ecosystem, and no visual workflow builder.
  Breadth of integrations is not a goal; a feature that does not make answers
  more checkable does not earn its place.
- **No hosted multi-tenant SaaS in v1.** Every relevant table carries
  `workspace_id` and workspace membership is RBAC-guarded, but that is
  scaffolding, not an isolation boundary — see
  [Tenancy & security model](#tenancy--security-model) for what is and is not
  enforced today. Running untrusted tenants against a single deployment is out
  of scope for v1.

## System context

```
                                 ┌──────────────┐
                                 │   Operator   │
                                 └──────┬───────┘
                                        │ browser
                          ┌─────────────▼──────────────┐
                          │      Next.js Web Client     │
                          │ (dashboard, canvas, explorer)│
                          └─────────────┬──────────────┘
                                        │ REST / SSE / WS · JWT
                          ┌─────────────▼──────────────┐
                          │        FastAPI Gateway      │
                          │ auth · users · rbac · audit │
                          └─────┬──────────┬─────────┬──┘
            ┌───────────────────┘          │         └────────────────────┐
            │                              │                              │
   ┌────────▼─────────┐          ┌─────────▼─────────┐         ┌──────────▼─────────┐
   │   Agent Runtime   │          │   Research Core   │         │  Evaluation Engine │
   │ LangGraph + LLMs  │          │  Planner/Tasks    │         │  Metrics & Bench   │
   └───┬────────┬──────┘          └──────┬────────────┘         └────────────────────┘
       │        │                        │
  ┌────▼──┐  ┌──▼────────────────────────▼──────────────────────────────┐
  │Memory │  │  Memory tier (extract → evolve → rank → fuse, durable)    │
  └───────┘  └──────────────┬──────────────────────┬─────────────────────┘
                            │                      │
                    ┌───────▼───────┐      ┌───────▼───────┐
                    │  PostgreSQL   │      │     Redis     │
                    │  + pgvector   │      │  cache tier   │
                    └───────────────┘      └───────────────┘
```

## Module boundaries (per phase)

| Phase | Module | Responsibility |
|-------|--------|----------------|
| 1 | `core` | config, logging, observability, DB engine, security |
| 1 | `auth` | users, sessions, JWT issuance, password hashing |
| 2 | `agents` | agent protocol, registry, LangGraph orchestration |
| 2 | `research` | tasks, plans, message bus |
| 3 | `memory` | episodic / semantic / procedural / KG memory |
| 4 | `rag` | ingestion, chunking, embeddings, hybrid retrieval, citations |
| 5 | `collab` | frontend workspace, agent visualization, sharing, live canvas sync |
| 6 | `attribution` | causal attribution per claim, learned retrieval recalibration ([ADR-0004](adr/0004-causal-attribution.md)) |
| 7 | `core`, `integrations` | rate limiting, shared cache, outbound connectors, leader election |
| 9 | `audit` | append-only record of security-relevant actions |

## Cross-cutting concerns

- **Configuration**: pydantic-settings, validated at startup; fail-fast on bad config.
- **Observability**: structured JSON logs, OpenTelemetry traces, Prometheus metrics.
- **Security**: bcrypt password hashing, JWT access+refresh, RBAC roles, audit log.
- **Resilience**: retry-with-backoff for I/O, circuit breakers for LLM providers.
- **Migrations**: Alembic, versioned and reversible.
- **Off-request-path work**: measurement and learning (attribution capture,
  causal analysis, recalibration training) run as `asyncio` tasks on their own
  DB sessions and swallow their own failures. A turn must never get slower, or
  fail, because of work that only observes it.

## Data ownership

- **PostgreSQL** = the system of record, and the only one. Users, workspaces,
  sessions, documents, chunks, memories, attribution runs — plus every vector,
  via pgvector (`vector(384)` with an HNSW cosine index).
- **Redis** = shared embedding cache, rate-limit counters, leader lock.

A single store keeps a retrieved chunk, its embedding, and its causal
attribution in one transaction and one join. Neo4j and Weaviate were listed
here and ran in compose until 2026-08-06 without a single line of code ever
connecting to them — no driver was even declared as a dependency. They were
removed rather than left as an implied capability.

## API design

- REST for CRUD + control plane.
- Server-Sent Events (SSE) for live agent stream.
- WebSocket for collaborative canvas sync.
- OpenAPI schema generated; consumed by `packages/api-contracts`.

## Tenancy & security model

- Single-tenant in Phase 1; multi-tenant `workspace_id` reserved on every table.
- Every authenticated request carries a JWT; routes are guarded by dependency.
- Secrets never logged; PII redacted in logs.
