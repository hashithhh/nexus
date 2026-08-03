# Deployment

Phase 1 ships with three deployment paths, in increasing order of "production":

1. **Docker Compose** — local dev / single-host staging.
2. **Kubernetes** — production-shape manifests.
3. **CI/CD** — GitHub Actions builds + tests on every push.

---

## 1. Docker Compose (recommended for getting started)

Brings up the full stack: PostgreSQL, Redis, Neo4j, Weaviate, the API, the web
app, plus Prometheus and Grafana.

```bash
cp .env.example .env          # then set a real JWT_SECRET
docker compose up --build
```

| Service     | URL                                |
|-------------|------------------------------------|
| Web         | http://localhost:3000              |
| API docs    | http://localhost:8000/docs         |
| Grafana     | http://localhost:3001 (admin/admin)|
| Prometheus  | http://localhost:9090              |
| Neo4j       | http://localhost:7474              |
| Weaviate    | http://localhost:8080              |

### Hot-reload dev variant
```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up
```

---

## 2. Kubernetes

Manifests live in [`infra/k8s/`](../infra/k8s). Apply in order:

```bash
kubectl apply -f infra/k8s/namespace.yml
kubectl apply -f infra/k8s/configmap.yml -f infra/k8s/secret.yml
kubectl apply -f infra/k8s/postgres-statefulset.yml -f infra/k8s/redis-statefulset.yml
kubectl apply -f infra/k8s/api-deployment.yml -f infra/k8s/web-deployment.yml
kubectl apply -f infra/k8s/ingress.yml
```

> ⚠️ `infra/k8s/secret.yml` contains **placeholder** base64 only. In a real
> cluster use sealed-secrets / external-secrets / Vault.

Images are built from the CI pipeline (see below); tag them with your registry
and update the Deployment `image:` fields before applying.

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
with this repo. The Kubernetes manifests above describe a single-instance
topology. What Phase 7 delivered is the *application-level* safety that makes
scaling out correct — the infrastructure to actually do it is still yours to
write.

Sticky sessions are not required. The only long-lived connections are the SSE
agent stream and the workspace WebSocket, both of which reconnect cleanly.

## Observability

- **Metrics**: API exposes `/metrics` (Prometheus format). Grafana is
  pre-provisioned with a Prometheus datasource and an "API Overview" dashboard
  (requests/s, p95 latency, in-flight requests).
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
