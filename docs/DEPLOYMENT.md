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
cp .env.example .env          # set a real JWT_SECRET (32+ chars) and an OPENAI_API_KEY
docker compose up --build
```

| Service     | URL                                |
|-------------|------------------------------------|
| Web         | http://localhost:3000              |
| API docs    | http://localhost:8000/docs         |
| Metrics     | http://localhost:8000/metrics      |

`postgres`, `redis`, `api`, and `web` all publish to `127.0.0.1` only (not
`0.0.0.0`) — the ports above work from the machine running Compose, but
nothing on the network can reach them directly. That is deliberate: the only
thing meant to be internet-facing is the reverse proxy (see below). Override
`API_BIND` / `WEB_BIND` / `POSTGRES_BIND` / `REDIS_BIND` if a given
deployment genuinely needs a different bind address.

Without `OPENAI_API_KEY`, `EMBEDDING_PROVIDER=auto` (the default) falls back
to a non-semantic hash provider **in development and test only** — see the
note in the root README. In `ENV=staging` or `ENV=production` the app
refuses to start with that combination instead of silently serving broken
retrieval; set `OPENAI_API_KEY`, or set `EMBEDDING_PROVIDER=local` explicitly
if a keyword-only deployment is genuinely intended.

### Hot-reload dev variant
```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up
```

---

## 2. HTTPS / reverse proxy

`docker-compose.prod.yml` adds a Caddy service that terminates TLS and
reverse-proxies to `web` (everything) and `api` (`/api/*`, which also covers
the SSE agent stream and the workspace WebSocket — see
`infra/caddy/Caddyfile`):

```bash
cp .env.example .env
# set DOMAIN=your-real-domain.example, plus JWT_SECRET, OPENAI_API_KEY, etc.
docker compose -f docker-compose.yml -f docker-compose.prod.yml up --build -d
```

**What this repo cannot do for you:** `DOMAIN` has to be a real, publicly
resolvable domain with a DNS A/AAAA record pointed at the host's IP before
Caddy can obtain a Let's Encrypt certificate automatically. Without one,
Caddy falls back to serving plain HTTP on `:80` (usable for local testing, or
behind a cloud load balancer / Cloudflare that terminates TLS itself instead
of Caddy — point that at port 80 and skip the Caddy service entirely if so).
Registering a domain and pointing DNS at your host is outside what any
config change here can provide.

`api`/`web`/`postgres`/`redis` stay bound to `127.0.0.1` per above, so Caddy
(reachable on the internal `research-net` network regardless of host port
bindings) is the only container-facing service exposed to the internet.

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
  every host already has somewhere to send it. Set `METRICS_TOKEN` and the
  scraper must send `Authorization: Bearer <token>` — required once the API
  port is reachable from anywhere the scraper isn't.
- **Tracing**: OpenTelemetry export is opt-in — set `ENABLE_OTEL=true` and
  `OTEL_EXPORTER_OTLP_ENDPOINT` to an OTLP collector.
- **Logs**: structured JSON in production, pretty console in development. Every
  log line carries a `request_id` for correlation.

---

## Security

- **Every response** carries HSTS, `X-Content-Type-Options`, `X-Frame-Options`,
  `Referrer-Policy`, and a locked-down `Permissions-Policy`
  (`SecurityHeadersMiddleware`).
- **JWT_SECRET must be at least 32 characters** — the app refuses to start
  otherwise, and refuses the placeholder value from `.env.example` even at
  32+ characters.
- **Refresh tokens are revocable.** `POST /auth/logout` denylists the
  supplied refresh token in Redis (TTL matches the token's remaining life);
  a revoked token is rejected by `POST /auth/refresh`. Fails open like the
  rate limiter and cache — a Redis outage does not lock users out, it just
  narrows the window in which a revoked-but-unexpired token would still work.
- **Security-relevant actions are audited.** User registration, login,
  logout, token refresh, and workspace create/update/delete/membership/role
  changes each write an append-only row to `audit_log` (migration `0012`),
  in the same transaction as the change itself.
- **Both Docker images run as non-root** (`appuser`/`nextjs`, uid 1001).
- **Backend dependencies are pinned exactly** in `apps/api/requirements.lock.txt`
  (see that file for how to regenerate it); the frontend Docker build uses
  `npm ci` against `apps/web/package-lock.json`, not `npm install`.
- **Embeddings fail loudly, not silently, in staging/production.** If
  `EMBEDDING_PROVIDER=auto` would resolve to the non-semantic hash provider
  (no `OPENAI_API_KEY`) in `ENV=staging` or `ENV=production`, the app refuses
  to start rather than serving degraded retrieval with no visible error.

---

## Database migrations

The API container runs `alembic upgrade head` on startup. To run manually:

```bash
cd apps/api
alembic upgrade head
```

Roll back: `alembic downgrade -1`.
