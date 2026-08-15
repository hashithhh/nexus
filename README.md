# Multi-Agent AI Research Platform

A multi-agent AI research platform whose answers are *verifiable*: after every
answer, the system measures which retrieved chunks causally produced which
claim — necessity and sufficiency, not merely which sources were cited. Those
measurements are surfaced per claim in the UI and fed back into retrieval
ranking, so the system learns from what actually supported its answers. Around
that core it does the usual work of a research assistant: routing queries to
specialist agents, hybrid retrieval over ingested documents, and long-term
memory.

> **Status:** deployed and running. Phases 1–6 shipped, including the causal
> attribution and recalibration loop. See [`docs/ROADMAP.md`](docs/ROADMAP.md)
> for what is and is not done, and
> [`docs/PHASE6_BENCHMARK.md`](docs/PHASE6_BENCHMARK.md) for measured results.

## Non-goals

- **Not a general agent framework competitor** — the differentiator is
  verifiability, not orchestration breadth. There is deliberately no plugin
  ecosystem, no visual workflow builder, and no attempt to match the surface
  area of LangChain or similar. Work that does not make answers more
  checkable is out of scope.
- **No hosted multi-tenant SaaS in v1.** Every table carries `workspace_id`
  and membership is RBAC-guarded, but that is a scaffold for future work, not
  a tenancy boundary anyone should rely on today. See
  [Tenancy & security model](docs/ARCHITECTURE.md#tenancy--security-model).

---

## Architecture (high level)

```
┌──────────────────────────────────────────────────────────────────┐
│                        Next.js 14 Web App                        │
│           (App Router · Tailwind · shadcn/ui · React Flow)       │
│      Chat · Knowledge · Memory · Agent graph · Workspaces        │
└───────────────────────────────┬──────────────────────────────────┘
                                │ HTTPS / JWT · SSE stream
┌───────────────────────────────▼──────────────────────────────────┐
│                      FastAPI Backend (async)                     │
│    Auth · Agents · Documents · Memory · Sessions · Workspaces    │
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

Two datastores, two application containers. The API also exposes `/metrics` in
Prometheus format — scrape it with whatever you already run; no observability
stack ships in the compose file.

## Monorepo layout

```
mvp_1/
├── apps/
│   ├── web/                 # Next.js 14 frontend
│   └── api/                 # FastAPI backend
├── packages/                # Shared types, schemas, config
│   ├── ts-types/            # Shared TypeScript types
│   └── api-contracts/       # OpenAPI-generated client types
├── .github/workflows/       # CI/CD
├── scripts/                 # Dev helpers
└── docs/                    # Architecture & ADRs
```

## Tech stack

| Layer        | Technology |
|--------------|------------|
| Frontend     | Next.js 14 (App Router), TypeScript, Tailwind, React Flow, Zustand, shadcn/ui |
| Backend      | FastAPI, Python 3.12, Pydantic v2, async |
| LLM calls    | Direct HTTP via `httpx` — OpenAI-compatible + Anthropic Messages. No orchestration framework. |
| Embeddings   | OpenAI `text-embedding-3-small` at 384 dims (Matryoshka), with an offline hash provider for tests |
| Relational   | PostgreSQL + pgvector (async via SQLAlchemy + asyncpg) — documents, chunks, vectors, memory, attribution |
| Cache        | Redis — shared embedding cache, rate limiting, leader lock |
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
Open the web app, register a user, and you'll land on the dashboard.

## Local development (without Docker)

This monorepo uses **Turborepo**. From the repo root:

```bash
npm install                       # installs turbo + all workspaces
```

### Backend
```bash
cd apps/api
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
# activate the venv, then turbo scripts find ruff/pytest/mypy on PATH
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
- [`docs/API_CONTRACTS.md`](docs/API_CONTRACTS.md) — auth, agents, sessions, documents, memory
- [`docs/SSE_PROTOCOL.md`](docs/SSE_PROTOCOL.md) — streaming event schema (SSE v2)
- [`docs/NEXUS_FRONTEND_SPEC.md`](docs/NEXUS_FRONTEND_SPEC.md) — frontend design system + architecture
- [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md)
- [`docs/adr/`](docs/adr/) — Architecture Decision Records

## LLM provider keys

The agents call an LLM provider over HTTP; set at least one key in `.env`
(`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GROQ_API_KEY`, or
`TOGETHER_API_KEY`). Without a key, the pipeline still runs and streams
its routing/retrieval/tool events, but the final completion returns a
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
