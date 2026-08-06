# Deployment

Two paths:

1. **Docker Compose** — local dev and single-host staging.
2. **CI/CD** — GitHub Actions builds + tests on every push.

Kubernetes manifests lived in `infra/k8s/` until 2026-08-06 and were removed
before launch. They described a single-instance topology — the same thing
compose already does — for a product with no users, and every change to the
compose stack had to be mirrored into nine YAML files nobody applied.
Recoverable from git history when there is a cluster to run them on.

---

## 1. Docker Compose

Brings up four services: PostgreSQL (with pgvector), Redis, the API, and the
web app.

```bash
cp .env.example .env          # set a real JWT_SECRET and an OPENAI_API_KEY
docker compose up --build
```

| Service     | URL                                |
|-------------|------------------------------------|
| Web         | http://localhost:3000              |
| API docs    | http://localhost:8000/docs         |
| Metrics     | http://localhost:8000/metrics      |

Without `OPENAI_API_KEY` the app boots but embeddings degrade to a
non-semantic hash provider; see the note in the root README.

### Hot-reload dev variant
```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up
```

---

## 3. CI/CD (GitHub Actions)

Three workflows in [`.github/workflows/`](../.github/workflows):

| Workflow      | Trigger                  | What it does                                  |
|---------------|--------------------------|-----------------------------------------------|
| `backend.yml` | push/PR on `apps/api/**` | ruff + mypy + pytest with coverage            |
| `frontend.yml`| push/PR on `apps/web/**` | eslint + tsc + `next build`                   |
| `docker.yml`  | push to `main` / tags    | Builds `research-api` and `research-web` images with Buildx caching |

To publish images, add registry credentials as repository secrets and switch the
`docker.yml` `push: false` to `push: true` with your image tag.

---

## Running multiple replicas (Phase 7)

The API is safe to run as several workers or replicas behind a load balancer.
Three pieces of shared state make that true, and all three need **the same
Redis** across every replica — not one per pod:

| Concern | Mechanism | Behaviour without Redis |
|---|---|---|
| Rate limiting | `ratelimit:*` counters | Fails **open** — traffic allowed, unlimited |
| Shared cache | `cache:*` entries | Fails **open** — recomputes, no error |
| Scheduled training | `leader:*` lock | Fails **closed** — no replica trains |

The directions differ on purpose. The cache and limiter degrade toward *doing
the work*, because refusing traffic is worse than not limiting it. The leader
lock degrades toward *not* doing the work, because a delayed training round
costs nothing while every replica assuming leadership is the stampede the lock
exists to prevent.

Each is guarded by a circuit breaker, so a Redis outage costs one slow call per
30s cooldown rather than a connection timeout on every request.

Relevant settings:

```bash
RATE_LIMIT_ENABLED=true              # per-user/IP request budgets
RATE_LIMIT_AGENT_PER_MINUTE=20       # the one that protects model spend
CACHE_ENABLED=true                   # shared tier behind in-process caches
RECALIBRATION_TRAINING_ENABLED=true  # safe on every replica; only one trains
```

**Not included:** no load balancer, ingress, or autoscaling configuration ships
with this repo, and the compose file describes a single-instance topology. What
Phase 7 delivered is the *application-level* safety that makes scaling out
correct — the infrastructure to actually do it is still yours to write.

Sticky sessions are not required. The only long-lived connections are the SSE
agent stream and the workspace WebSocket, both of which reconnect cleanly.

## Observability

- **Metrics**: API exposes `/metrics` (Prometheus format) with requests/s, p95
  latency, and in-flight requests. Point an existing Prometheus at it — no
  scraper or dashboard ships in this repo. A bundled Prometheus + Grafana pair
  was removed on 2026-08-06: two containers and a provisioned dashboard is a
  lot of moving parts to carry pre-launch when the endpoint is standard and
  every host already has somewhere to send it.
- **Tracing**: OpenTelemetry export is opt-in — set `ENABLE_OTEL=true` and
  `OTEL_EXPORTER_OTLP_ENDPOINT` to an OTLP collector.
- **Logs**: structured JSON in production, pretty console in development. Every
  log line carries a `request_id` for correlation.

---

## Database migrations

The API container runs `alembic upgrade head` on startup. To run manually:

```bash
cd apps/api
alembic upgrade head
```

Roll back: `alembic downgrade -1`.
