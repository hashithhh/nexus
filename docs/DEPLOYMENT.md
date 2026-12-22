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
the SSE agent stream — see `infra/caddy/Caddyfile`):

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

Four workflows in [`.github/workflows/`](../.github/workflows):

| Workflow      | Trigger                  | What it does                                  |
|---------------|--------------------------|-----------------------------------------------|
| `backend.yml` | push/PR on `apps/api/**` | ruff lint + format, mypy against a pinned baseline, pytest with coverage, and a lockfile job that installs `requirements.lock.txt` alone and runs `pip check` |
| `frontend.yml`| push/PR on `apps/web/**` | eslint + tsc + `next build`, plus the 16-test Playwright suite |
| `docker.yml`  | push to `main` / `v*` tags | Builds both images and publishes them to GHCR (PRs build only) |
| `deploy.yml`  | `v*` tags, or manual     | Pulls the published images onto the production host over SSH |

**mypy is gated, not clean.** `apps/api/scripts/mypy_gate.py` allows the
existing 60-error baseline and fails on any increase. It also fails when the
count *drops*, printing the new number to pin — so improvements get locked in
instead of leaving headroom for the next regression. Lower `BASELINE` in that
file when you fix errors; never raise it to turn a build green.

### Publishing

Images go to `ghcr.io/<owner>/nexus-api` and `ghcr.io/<owner>/nexus-web`,
authenticated with the built-in `GITHUB_TOKEN` — no registry secret to set up.

One repository **variable** is required before the web image can publish:

```
NEXT_PUBLIC_API_URL = https://your-domain.example
```

Next.js inlines every `NEXT_PUBLIC_*` value at build time, so this is compiled
into the bundle and cannot be changed by restarting the container with a
different environment. An image built against the `http://localhost:8000`
default starts perfectly and fails every API call in the browser, so the web
job never publishes without it. Set it to the site's own origin — Caddy routes
`/api/*` to the API on the same host. Keep it absolute rather than a relative
path.

How that is enforced depends on what you are doing. Tagging a `v*` release
**fails** the build: you meant to ship, and an image nobody can reach is not
shippable. Pushing to `main` without the variable only **skips** the push,
with a notice — not yet having a domain is an ordinary pre-launch state, and
the same one `deploy.yml` skips rather than failing. The image is built in
both cases; only the publish is withheld.

### Deploying

`deploy.yml` runs on any `v*` tag, and on demand via **Actions → Deploy → Run
workflow** with the branch or tag whose commit has already been published. Tag deployment waits for both Docker builds. The host verifies the revision label on each `sha-<commit>` image before switching. Configure these on a `production` environment
(add required reviewers there if you want deploys to need an approval):

| Name | Kind | Purpose |
|---|---|---|
| `DEPLOY_HOST` | secret | Hostname or IP of the target |
| `DEPLOY_USER` | secret | SSH user, in the `docker` group |
| `DEPLOY_SSH_KEY` | secret | Private half of a deploy-only keypair |
| `DEPLOY_KNOWN_HOSTS` | secret | Output of `ssh-keyscan -H <host>`, generated from a trusted network |
| `DEPLOY_PATH` | variable | Checkout path on the host (default `/opt/nexus`) |

`DEPLOY_KNOWN_HOSTS` is required, not optional. Falling back to an
`ssh-keyscan` at deploy time would trust whatever machine answers on that IP,
which is the attack a known host key exists to prevent.

With no `DEPLOY_HOST` set the job skips with a notice instead of failing, so
tagging a release before you have a host does not paint the history red.

**Preparing the host**, once:

```bash
git clone <this repo> /opt/nexus && cd /opt/nexus
cp .env.example .env      # set JWT_SECRET (32+ chars), OPENAI_API_KEY, DOMAIN
docker login ghcr.io      # only if the packages are private
```

Each deploy then checks out the same revision the images were built from,
rewrites `API_IMAGE`/`WEB_IMAGE` in that `.env`, pulls, and restarts with
`--no-build`. The revision pin keeps the compose files and the code inside the
containers on one version; the `.env` rewrite means a later manual
`docker compose up` on the host reproduces the same deployment rather than
rebuilding from source.

Schema migrations need no step of their own: the API image's `CMD` runs
`alembic upgrade head` before `uvicorn`, so the container migrates itself on
start. That holds for the single-instance topology described here — if you run
several API replicas, move migrations into a one-shot step ahead of the
restart rather than letting every replica race on them.

The job fails if the API container never reaches `healthy`, then checks
`https://<your-domain>/health` from outside. That second check is not
redundant: the container-local one passes happily with DNS, TLS, or the
reverse proxy broken.

### Rolling back

If the Compose health wait fails, the host attempts to restore its previous checkout and image references. A public endpoint failure after the restart needs investigation. To roll back manually, select the previous tag when dispatching Deploy. Images are immutable and
every build is tagged with its version, its `major.minor`, and its full commit
SHA, so a rollback is a redeploy rather than a rebuild.

Note that this rolls back *code*, not the database. Migrations are applied on
start and are not reversed by deploying an older image; if a release contains
a destructive migration, restore from a backup rather than relying on a
rollback.

---

## Running multiple replicas (Phase 7)

The API is safe to run as several workers or replicas behind a load balancer.
Two pieces of shared state make that true, and both need **the same
Redis** across every replica — not one per pod:

| Concern | Mechanism | Behaviour without Redis |
|---|---|---|
| Rate limiting | `ratelimit:*` counters | Fails **open** — traffic allowed, unlimited |
| Shared cache | `cache:*` entries | Fails **open** — recomputes, no error |

Each is guarded by a circuit breaker, so a Redis outage costs one slow call per
30s cooldown rather than a connection timeout on every request.

Relevant settings:

```bash
RATE_LIMIT_ENABLED=true              # per-user/IP request budgets
RATE_LIMIT_AGENT_PER_MINUTE=20       # the one that protects model spend
CACHE_ENABLED=true                   # shared tier behind in-process caches
```

**Kubernetes:** `deploy/helm/nexus` deploys the API, job workers, model
gateway and web client, with a per-revision migration Job, an optional
Ingress, and KEDA scaling of workers on queued jobs (zero when idle). See
[its README](../deploy/helm/nexus/README.md) for values, the kind walkthrough
and measured scaling. The compose files remain the single-host topology.

Sticky sessions are not required. The only long-lived connection is the SSE
agent stream, which reconnects cleanly.

## Observability

- The API exposes Prometheus counters and histograms at `/metrics`. Configure METRICS_TOKEN and send it as a bearer token. See [operations](OPERATIONS.md) for the optional monitoring overlay and alert rules.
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
  otherwise. With `ENV=staging` or `ENV=production` it also refuses any secret
  this repository publishes: the `.env.example` value, anything containing
  `change-me`, `dev-only`, `insecure` or `not-for-production`, and strings with
  fewer than 10 distinct characters (`is_placeholder_secret()` in
  `app/core/config.py`). `docker-compose.prod.yml` sets `ENV=production` for the
  API, and `scripts/bootstrap.sh` writes a random secret into a new `.env`.
  Generate one with `python -c 'import secrets; print(secrets.token_urlsafe(48))'`.
- **Refresh tokens rotate and are single-use.** `POST /auth/refresh` consumes
  the presented token with one atomic Redis `SET NX` and issues a new pair in
  the same session family. A repeat within 30 seconds (two tabs refreshing at
  once) is refused but leaves the session alone. A later replay of a used
  token revokes the whole family, which signs out both the attacker and the
  user and is audited as `auth.token.reuse_detected`. `POST /auth/logout`
  revokes the presented token and its family. TTLs match the token or session
  lifetime. All of this fails open like the rate limiter and cache: a Redis
  outage does not lock users out, it only suspends reuse detection and
  revocation while Redis is down.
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
