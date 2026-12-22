# Nexus

Nexus is a research workspace for asking questions about documents and checking the evidence behind an answer. Open a highlighted claim to see its strongest supporting passage and how its support score changes when that passage is removed.

[Try the sample document](docs/demo/README.md) · [Inspect measured results](docs/EVIDENCE.md) · [Run local models and workers](docs/OPERATIONS.md) · [Explore the architecture](docs/ARCHITECTURE.md) · [View the mobile layout](docs/screenshots/mobile.png)

![Nexus chat workspace with an upload control and four research prompts](docs/screenshots/workspace.png)

*Production build shown with a synthetic account on the local review stack.*

## Engineering results

- A [Helm chart](deploy/helm/nexus) with [KEDA](docs/EVIDENCE.md#kubernetes-and-keda) scales job workers from zero on queue depth: 0 to 4 workers in about 22 s for a 100-job burst on kind. Its first run found that one account's background ingestion could take the API offline: a `FOR UPDATE` admission lock waited behind workers' foreign-key locks until the connection pool ran out. That lock is now `FOR NO KEY UPDATE`.
- A [quality gate](docs/EVIDENCE.md#quality-gate) runs in backend CI on every push and pull request that touches the API. Its first run showed the evidence checker accepted claims with a changed number ("31 percent" against a source saying 24); it now flags 12 of 12. Qwen3 4B through the gateway answered 14 of 14 questions and refused all 5 unanswerable ones on this deliberately easy set.
- A [model gateway](apps/gateway/README.md) queues, health-checks and fails over between Ollama and llama.cpp. On one laptop, [weighting by measured speed](docs/EVIDENCE.md#model-gateway) kept 58 tok/s where naive balancing fell to 31. Killing the primary mid-run moved all eight waiting requests to the other backend.
- A [worker crash drill](docs/EVIDENCE.md#worker-crash-recovery) killed the first claimant. A second worker saved one document in 5.052 seconds from the first claim with a five-second test lease. [Inspect the recorded events](docs/evidence/recovery.json).
- A [30-minute local workload](docs/EVIDENCE.md) with 500 simulated readers produced 177,548 requests at 75 ms p95 with 48 disconnects. A shorter follow-up recorded zero failures and higher p95 latency. Neither run generated answers.
- Across [300 SciFact test queries](docs/evidence/scifact.json), hybrid retrieval reached .680 nDCG@10 versus .652 for BM25. The comparison against MiniLM alone was inconclusive.

[View job history after a local model turn](docs/screenshots/activity.png)

## How evidence reaches an answer

1. The research agent runs a hybrid search (vector + keyword) over your documents and the recent conversation.
2. The agent builds a prompt within its context budget. Citations and background attribution use the document excerpts that actually fit.
3. A background job estimates support for each claim using term coverage and embedding similarity, and marks a claim unsupported if any number it states is missing from the passages. It measures how much support remains after removing a passage. This estimates evidence strength. It cannot establish factual truth or reveal the model’s internal reasoning.

## Non-goals

- **Not a general agent framework competitor** — the differentiator is
  verifiability, not orchestration breadth. There is deliberately no plugin
  ecosystem, no visual workflow builder, and no attempt to match the surface
  area of LangChain or similar. Work that does not make answers more
  checkable is out of scope.
- **Not multi-tenant.** Accounts are isolated by `owner_id`; there is no team
  sharing, and the unused `workspace_id` columns are not a tenancy boundary.
  See [Tenancy and security](docs/ARCHITECTURE.md#tenancy-and-security).

---

## Architecture (high level)

```
┌──────────────────────────────────────────────────────────────────┐
│                        Next.js 15 Web App                        │
│           (App Router · Tailwind · shadcn/ui)                    │
│            Chat · Knowledge · Activity · Settings                │
└───────────────────────────────┬──────────────────────────────────┘
                                │ HTTPS / JWT · SSE stream
┌───────────────────────────────▼──────────────────────────────────┐
│                      FastAPI Backend (async)                     │
│             Auth · Agents · Documents · Sessions                 │
│                                                                  │
│   ┌──────────────────────────────────────────────────────────┐   │
│   │   Retrieve → Answer → Causal attribution (off-path)      │   │
│   │   necessity / sufficiency per claim, not just citations  │   │
│   └──────────────────────────────────────────────────────────┘   │
└─────────────────┬──────────────────────────┬─────────────────────┘
                  │                          │
          ┌───────▼────────┐        ┌────────▼───────┐
          │   PostgreSQL   │        │     Redis      │
          │   + pgvector   │        │  cache tier    │
          │  (all state)   │        │                │
          └────────────────┘        └────────────────┘
```

PostgreSQL owns durable state. Redis handles caching and rate
limits. The API exposes Prometheus metrics at `/metrics`. The optional monitoring overlay provides Prometheus, alert rules, Grafana and Jaeger.

## Monorepo layout

```
nexus-ai/
├── apps/
│   ├── web/                 # Next.js 15 frontend (API types generated from api/openapi.json)
│   ├── api/                 # FastAPI backend; openapi.json is the committed API contract
│   └── gateway/             # OpenAI-compatible model gateway for Ollama / llama.cpp
├── deploy/helm/nexus/       # Helm chart, KEDA-scaled workers
├── infra/                   # Caddy (TLS), Prometheus / Grafana / Jaeger
├── .github/workflows/       # CI/CD
├── scripts/                 # Dev helpers
└── docs/                    # Architecture, evidence & ADRs
```

## Tech stack

| Layer        | Technology |
|--------------|------------|
| Frontend     | Next.js 15 (App Router), TypeScript, Tailwind, Zustand, shadcn/ui |
| Backend      | FastAPI, Python 3.12, Pydantic v2, async |
| LLM calls    | Direct HTTP via `httpx` — OpenAI-compatible + Anthropic Messages. No orchestration framework. |
| Embeddings   | OpenAI `text-embedding-3-small` at 384 dims (Matryoshka), with an offline hash provider for tests |
| Relational   | PostgreSQL + pgvector (async via SQLAlchemy + asyncpg) — documents, chunks, vectors, attribution |
| Cache        | Redis — shared embedding cache, rate limiting |
| Infra        | Docker, Docker Compose, GitHub Actions |

## Quick start

### Prerequisites
- Docker & Docker Compose
- (optional, for local dev) Node 20+, Python 3.12+

### 1. Configure
```bash
cp .env.example .env
# edit .env: set a real JWT_SECRET (32+ characters), and an OPENAI_API_KEY
```

> **Set `OPENAI_API_KEY`.** In local `ENV=development` the app still runs
> without it — embeddings fall back to a local hash provider with no semantic
> content, so document search degrades to keyword matching and synonyms stop
> retrieving (startup logs `embedding_provider_degraded`). In `ENV=staging`
> or `ENV=production` this is no longer a silent degrade: the app **refuses
> to start** with `EMBEDDING_PROVIDER=auto` and no key, rather than serving
> broken retrieval with no visible error. If you add the key after ingesting
> documents, re-embed them: `cd apps/api && python scripts/reindex_embeddings.py`

### 2. Run the whole stack
```bash
docker compose up --build
```
- Web: http://localhost:3000
- API: http://localhost:8000  (docs at `/docs`, metrics at `/metrics`)

Postgres/Redis/API/web all bind to `127.0.0.1` only by default — fine for
this quick start, but see [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) for the
HTTPS reverse-proxy overlay (`docker-compose.prod.yml`) needed before
putting this on a real host with internet traffic.

### 3. Register & sign in
Open the web app and register to start a chat.

## Local development (without Docker)

This monorepo uses **Turborepo**. From the repo root:

```bash
npm install                       # installs turbo + all workspaces
```

### Backend
```bash
cd apps/api
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -c requirements.lock.txt -e ".[dev]"   # pinned to what the image ships
cd ../..  # keep the environment active for the workspace commands
```

### Frontend
The root `npm install` already installs the web workspace.

### Run everything via Turbo
```bash
npm run build         # build all packages in dependency order
npm test              # run tests across all packages
npm run lint          # lint all packages
npm run type-check    # type-check all packages
npm run dev           # start api + web in watch mode (persistent)
```

> On the backend, activate the Python venv before running turbo so `ruff`,
> `pytest`, and `mypy` are on PATH (CI installs them globally).

## Testing

For a reproducible check against PostgreSQL, activate the API environment and run
`bash apps/api/scripts/check_attribution.sh` from the repository root. Docker starts
a disposable pgvector database on loopback. The script applies migrations, rolls
back and reapplies the latest revision, then runs 24 concurrent requests with a
two-connection pool and zero overflow. It checks that every attribution run
completed and that the pool was cleaned up. It uses synthetic text, a stubbed
model and local embeddings. This checks concurrency and accounting, not answer
quality.

When upgrading a PostgreSQL deployment, run `alembic upgrade head` from
`apps/api` before starting the updated API. Revision `0014_message_flags` retains
moderation labels for new messages. Previous labels cannot be recovered.

```bash
# Everything (via Turbo)
npm test

# Backend only
cd apps/api && pytest

# Frontend end-to-end (Playwright, fully mocked backend)
cd apps/web && npm run test:e2e
```

## Documentation
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- [`docs/ROADMAP.md`](docs/ROADMAP.md)
- [`docs/API_CONTRACTS.md`](docs/API_CONTRACTS.md) — auth, agents, sessions, documents
- [`docs/SSE_PROTOCOL.md`](docs/SSE_PROTOCOL.md) — streaming event schema (SSE v2)
- [`docs/NEXUS_FRONTEND_SPEC.md`](docs/NEXUS_FRONTEND_SPEC.md) — frontend design system (July 2026 blueprint; feature sections are historical)
- [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md)
- [`docs/EVIDENCE.md`](docs/EVIDENCE.md) — measured results: quality gate, gateway, KEDA, retrieval, load
- [`apps/gateway/README.md`](apps/gateway/README.md) — model gateway
- [`deploy/helm/nexus/README.md`](deploy/helm/nexus/README.md) — Kubernetes chart and KEDA autoscaling
- [`docs/adr/`](docs/adr/) — Architecture Decision Records

## LLM provider keys

For [local Ollama](docs/OPERATIONS.md), no hosted model key is required. For a hosted provider, set at least one key in `.env`
(`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GROQ_API_KEY`, or
`TOGETHER_API_KEY`). Without a key, the pipeline still runs and streams
its retrieval/tool events, but the final completion returns a
graceful `error` event instead of generated text. Embeddings fall back to
a deterministic offline hash, so document ingestion and RAG work without
any key.

**Provider selection** is resolved in this order:

1. `LLM_PROVIDER` if set — an explicit override (`openai` / `anthropic` /
   `groq` / `together`).
2. The model name — `claude…` → Anthropic, `gpt…`/`o1…` → OpenAI, an
   explicit `groq`/`together` tag → that provider.
3. The single configured API key — e.g. a Groq-only `.env` running
   `DEFAULT_LLM_MODEL=llama-3.3-70b-versatile` routes to Groq even though
   the model name carries no provider tag.

So a minimal Groq setup is just:

```dotenv
GROQ_API_KEY=gsk_...
DEFAULT_LLM_MODEL=llama-3.3-70b-versatile
```

If several keys are set and the model name is ambiguous, add
`LLM_PROVIDER=groq` to be explicit.

## License
Proprietary. All rights reserved.
