# Multi-Agent AI Research Platform

An enterprise-grade, autonomous multi-agent AI operating system for research,
planning, reasoning, coding, retrieval, memory management, agent collaboration,
evaluation, and long-horizon task execution.

> **Status:** Phase 1 (Foundation) — runnable. See [`docs/`](docs/) for the roadmap.

---

## Architecture (high level)

```
┌──────────────────────────────────────────────────────────────────┐
│                        Next.js 14 Web App                        │
│            (App Router · Tailwind · shadcn/ui · React Flow)       │
└───────────────────────────────┬──────────────────────────────────┘
                                │ HTTPS / JWT
┌───────────────────────────────▼──────────────────────────────────┐
│                      FastAPI Backend (async)                      │
│   Auth · Agents · Memory · RAG · Research · Evaluation · Quantum  │
└──┬──────────┬───────────────┬───────────────┬─────────────────┬──┘
   │          │               │               │                 │
┌──▼───┐  ┌───▼────┐   ┌──────▼─────┐  ┌──────▼─────┐   ┌───────▼─────┐
│Postgr│  │ Redis  │   │   Neo4j    │  │  Weaviate  │   │  Prom/Graf  │
│ esQL │  │ cache/ │   │ KG memory  │  │  vectors   │   │ observability│
│      │  │  pubsub│   │            │  │            │   │             │
└──────┘  └────────┘   └────────────┘  └────────────┘   └─────────────┘
```

## Monorepo layout

```
mvp_1/
├── apps/
│   ├── web/                 # Next.js 14 frontend
│   └── api/                 # FastAPI backend
├── packages/                # Shared types, schemas, config
│   ├── ts-types/            # Shared TypeScript types
│   └── api-contracts/       # OpenAPI-generated client types
├── infra/                   # Docker, k8s, prometheus, grafana
├── .github/workflows/       # CI/CD
├── scripts/                 # Dev helpers
└── docs/                    # Architecture & ADRs
```

## Tech stack

| Layer        | Technology |
|--------------|------------|
| Frontend     | Next.js 14 (App Router), TypeScript, Tailwind, React Flow, Zustand, shadcn/ui |
| Backend      | FastAPI, Python 3.12, Pydantic v2, async |
| AI           | LangGraph, LangChain, LiteLLM (OpenAI / Claude / Llama / Qwen / GLM) |
| Relational   | PostgreSQL (async via SQLAlchemy + asyncpg) |
| Cache/Broker | Redis |
| Graph        | Neo4j |
| Vectors      | Weaviate |
| Infra        | Docker, Docker Compose, Kubernetes, GitHub Actions, Prometheus, Grafana |

## Quick start

### Prerequisites
- Docker & Docker Compose
- (optional, for local dev) Node 20+, Python 3.12+

### 1. Configure
```bash
cp .env.example .env
# edit .env (set a real JWT_SECRET)
```

### 2. Run the whole stack
```bash
docker compose up --build
```
- Web: http://localhost:3000
- API: http://localhost:8000  (docs at `/docs`)
- Grafana: http://localhost:3001 (admin/admin)
- Prometheus: http://localhost:9090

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
```

## Documentation
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- [`docs/ROADMAP.md`](docs/ROADMAP.md)
- [`docs/API_CONTRACTS.md`](docs/API_CONTRACTS.md)
- [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md)
- [`docs/adr/`](docs/adr/) — Architecture Decision Records

## License
Proprietary. All rights reserved.
