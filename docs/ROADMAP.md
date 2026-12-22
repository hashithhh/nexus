# Roadmap

> Current as of 2026-12-21 · [Architecture](ARCHITECTURE.md) · [Evidence](EVIDENCE.md) · [Operations](OPERATIONS.md)
>
> The 2026-12-21 and two 2026-12-19 entries below describe the product as it is now and supersede older entries where they conflict. Older entries are kept as history.

| Phase | Theme | Exit criteria | Status |
|-------|-------|---------------|--------|
| 1 | Foundation | User can sign in and reach a dashboard | Shipped |
| 2 | Core AI Platform | Agents collaborate on a research task | Shipped |
| 3 | Memory System | Agents persist and reuse prior work | Removed 2026-12-19 |
| 4 | Advanced RAG | Fact-grounded retrieval with citations | Shipped |
| 5 | Research Workspace | Visual task canvas, agent graph, workspace sharing | Removed 2026-12-19 (Activity page remains) |
| 6 | Causal Attribution ("The Wedge") | Answers say which source caused which claim; ranking refits from measured outcomes | Claim attribution shipped; learned ranking removed 2026-12-19 |
| — | Multi-Agent Collaboration | Autonomous delegating teams, reputation, failure recovery | Not started |
| 7 | Horizon Features (Scale Layer) | Plugin/tool-runtime decision, external tool marketplace design, API integrations layer, caching, load balancing, rate limiting | Shipped; Helm chart with Ingress and KEDA worker autoscaling added 2026-12-19 |
| — | Plugin Ecosystem | Plugin SDK, sandboxed execution, plugin registry, marketplace | Withdrawn (see below) |
| 9 | Governance + Production | Security hardening, audit logging, compliance/safety layer, MVP release, CI/CD, monitoring & alerts | Shipped; Prometheus rules and alert tests in `infra/monitoring` (optional overlay) |

Each phase is delivered incrementally; the project is runnable after every phase.

## Review fixes and a generated API contract — 2026-12-21

An independent review of the slimmed-down tree found places where the code
guaranteed less than the docs said. Each fix below has a test that fails
without it.

- **Auth.** A deployed environment (`ENV=staging|production`) refuses any JWT
  secret this repository publishes. Before this, the `.env.example` value
  passed validation, and `docker-compose.prod.yml` now sets `ENV=production`
  for the API. Refresh tokens are single-use: a replayed token revokes its
  whole session family (RFC 9700 §4.14.2), with a 30-second grace window for
  tabs refreshing at once. Previously a rotated token kept working until it
  expired.
- **Evidence.** The number check now tells `.5` from `5`. Tokenized
  identically, they had let a passage reporting half a percent support a
  claim of five percent. The quality gate covers the case.
- **Gateway.** A backend stream that ends without `[DONE]` or a
  `finish_reason` is a failure: it falls back before the first token and is
  an error after it. The gateway no longer reports a truncated answer as a
  completed generation.
- **Data scope.** Every chunk search requires an owner. Metadata filters
  match identically on PostgreSQL and SQLite, and a new `postgres` test
  marker runs those cases on real pgvector in CI. Account hard-delete removes
  Lodestone vectors, and audits any it cannot remove. The data export
  includes attribution runs, which keep their own copies of questions,
  answers and passages.
- **Jobs and deployment.** Dead-letter retry takes the same
  `FOR NO KEY UPDATE` account lock as admission. The Helm gateway reads
  `GATEWAY_API_KEY` and keeps backend credentials in a Secret, and disabling
  the worker Deployment gives the API in-process workers. Caddy no longer
  receives the application's `.env`.
- **API contract** ([ADR-0007](adr/0007-generated-api-types.md)).
  `apps/api/openapi.json` is committed, and the frontend's API types are
  generated from it. The hand-written types it replaced had already drifted.
  CI fails on drift in either direction. The unused `packages/` workspace is
  removed.
- **Slow evidence.** A status endpoint lets the answer view keep waiting, with
  backoff, for attribution that lands minutes later behind a queue. The e2e
  mocks now speak the SSE v2 protocol the backend actually emits.
- **Retired data.** Migration 0020 kept the old memories table as
  `legacy_memories` rather than dropping user data. Admin export includes it,
  and hard-delete removes a user's rows from it.

## Model gateway, quality gate, Kubernetes — 2026-12-19

Added after the removals below, each measured in [EVIDENCE.md](EVIDENCE.md).

- **Model gateway** (`apps/gateway`). An OpenAI-compatible service in front of
  Ollama and llama.cpp: bounded per-backend queues (429 when full), health
  probes, least-expected-latency routing, fallback until the first token, and
  TTFT, tokens-per-second and queue-wait metrics. `LLM_PROVIDER=gateway`
  routes the API through it.
- **Quality gate** (`apps/api/evals`). 19 fixed questions through the real
  pipeline on every backend CI run; any metric below the committed baseline
  fails the build. Its first run found the evidence checker accepted claims
  with a changed number; claims are now unsupported unless every number they
  state appears in the evidence.
- **Helm chart with KEDA** (`deploy/helm/nexus`). Workers scale from zero on
  queued jobs. The first kind run found that the per-account admission lock
  (`FOR UPDATE`) starved behind workers' foreign-key locks until the API's
  connection pool ran out; it is now `FOR NO KEY UPDATE`.

## Focus on document evidence — 2026-12-19

Nexus is narrowed to one job: upload documents, ask questions, and see which
passages support each claim, on local or hosted models. Features that did not
serve that job were removed. This entry supersedes older notes below where they
conflict.

- **Learned ranking (recalibration) removed.** It was off by default
  (`recalibration_enabled=False`), trained hourly anyway, and its first benchmark
  found 1 improvement in 20 runs. Removed: `recalibration.py`, `ranker.py`,
  `trainer.py`, `benchmark.py`, `replay.py`, `core/leader.py`, the
  `/attribution/recalibration/*` and `/attribution/{id}/replay` endpoints, the
  "Replay ranking" button, and the two weight tables (migration
  `0018_drop_recalibration`). Claim-level attribution is unchanged.
- **Legacy pages and the model override box removed.** `/dashboard`, `/agents`
  and `/memory` only redirected. The free-text model override expected exact
  model names; model choice returns with the model gateway.
- **One agent instead of three.** The Coding and Writing agents differed from the
  Research agent only in their system prompt, and the keyword router chose
  between them. Every query now runs on `ResearchAgent`; the routing
  `reasoning` SSE event is no longer emitted.
- **Cost estimates and the daily turn limit removed.** Local models have no
  per-token price and most providers had no configured price, so the estimate
  was usually blank. `DAILY_TURN_LIMIT`, `MODEL_PRICES` and
  `turn_usage.estimated_usd` (migration `0019_drop_turn_cost`) are gone. Per-turn
  token counts, durations and the per-minute rate limit stay; Activity shows a
  success rate instead of cost.
- **Chat memory removed.** Automatic extraction stored LLM-written "facts" about
  the user and mixed them into retrieval next to document passages, where they
  could steer answers without being citable evidence. Removed: `app/memory/`
  (extraction, evolution, ranking, fusion, persistence), `/memories` and
  `/workspaces/{id}/memories`, Settings → Memory, the Memory tab in the context
  panel, team memory sharing, and the `memories` table (migration
  `0020_drop_memories`). Context assembly moved to `app/rag/retrieval/context.py`
  and now uses conversation history and documents only. Admin export no longer
  has a `memories` field.
- **Team workspaces and live collaboration removed.** Sharing a conversation
  with a workspace, presence, typing indicators and the Redis relay that synced
  them across API replicas served a multi-user product Nexus is not. Removed:
  `routers/collab.py` (WebSocket), `routers/workspaces.py`, session sharing,
  the Team page, `WORKSPACE_CHANNEL`, and the two-replica presence drill
  (`check_replicas.sh`, `replica_smoke.py`) with its CI step. Sessions are now
  readable by their owner only. The `workspaces` and `workspace_members` tables
  and the `workspace_id` columns stay as an unused scaffold, so no migration.

## Phase 6 milestone status

Phase 6 tracks four milestones (see [ADR-0004](adr/0004-causal-attribution.md)):

| Milestone | Status | Evidence |
|---|---|---|
| 1. Causal Attribution Trace | Shipped | `app/attribution/{capture,engine,claims}.py`, `routers/attribution.py`, `attribution-panel.tsx` |
| 2. Self-Recalibrating Retrieval Ranker | Shipped | `recalibration.py`, `ranker.py`, `trainer.py`. Cold start via `recalibration_min_samples` + empirical-Bayes prior shrinkage. Hysteresis: a challenger is fit on a train split and promoted only if it beats the incumbent on held-out loss by `recalibration_promotion_margin`; rejected sets are still versioned. Tested in `test_recalibration.py`. |
| 3. Reasoning Chain Replay | Shipped | `replay.py`, `POST /attribution/{message_id}/replay`, replay diff in `attribution-panel.tsx`. Deterministic and LLM-free — re-scores stored chunks, never re-retrieves. Exposed as API + UI rather than the sketched `nexus run verify` CLI, since the repo has no CLI surface. |
| 4. Benchmark & Publish | Harness shipped; no production numbers yet | `benchmark.py`, `GET /attribution/recalibration/benchmark`, [PHASE6_BENCHMARK.md](PHASE6_BENCHMARK.md). Harness behaviour verified on synthetic runs. Real before/after figures need live traffic with a promoted weight set — the results table is deliberately empty rather than filled with invented numbers. |

Phase 6's code is complete. What remains is empirical: run the benchmark
against real traffic and record the numbers in
[PHASE6_BENCHMARK.md](PHASE6_BENCHMARK.md). Until that table has entries, the
claim "recalibration improves retrieval" rests on construction and synthetic
tests, not on production evidence.

## Phase 7 delivery notes

| Item | Where |
|---|---|
| Rate limiting | `app/core/ratelimit.py` — per-user/IP, fail-open, circuit-broken |
| Caching | `app/core/cache.py` — shared Redis tier behind the in-process embedding LRU |
| API integrations layer | `app/integrations/connector.py` — timeouts, method-aware retries, per-provider breaker |
| Load balancing (app-level only) | `app/core/leader.py` — cluster leader lock; removes the Phase 6 "one worker only" runbook step. Makes running replicas *correct*; does not run them |

Carry forward:

- **Load balancing is application-level only.** The app is now safe to run as
  multiple replicas; no LB, ingress, or autoscaling configuration ships with
  it, and `DEPLOYMENT.md` describes a single-instance topology. What Phase 7
  delivered is the shared-state safety that makes scaling out correct — rate
  limiting, cache, and the training lock all coordinating through one Redis.
  The infrastructure to actually run more than one replica is still unwritten.
  See DEPLOYMENT.md's "Running multiple replicas (Phase 7)" section, which has
  the per-mechanism failure directions and the same "Not included" caveat.

## Plugin ecosystem — withdrawn

The registry was built (models, migration, capability manifests, runtime
dispatch, registry API, 72 tests) and then removed on 2026-08-04, before it
ever reached `main`.

The reason is that its central premise never landed. ADR-0005 chose WASM as
the runtime for untrusted plugin code, because in-process Python hands third
parties the database session and every API key in the process, and there is no
supported way to sandbox it. That WASM host was never built — it needs a
dependency not in this tree and artifact storage that does not exist. What
shipped was therefore a registry for plugins that could not run: only `remote`
plugins executed, isolated by the network rather than by any sandbox.

Carrying a well-tested subsystem whose purpose is unreachable is worse than
not having it. It has to be maintained, it appears in the API surface, and it
implies a capability the product does not have.

The decision records are kept as [ADR-0005](adr/0005-plugin-tool-runtime.md)
and [ADR-0006](adr/0006-tool-marketplace.md), both marked Withdrawn. ADRs are
a historical log — the reasoning about sandbox choice and capability
granularity stays valid, and deleting it would only mean rediscovering it if
plugins are ever revisited. The implementation is recoverable from git history
at `da5c331`.

## MVP scope reduction — 2026-08-06

A pre-launch audit cut the product to what the core story actually needs:
*fast, trustworthy, evidence-backed research with persistent knowledge.*

**The headline fix.** `LocalHashEmbeddingProvider` was the only embedding
implementation in the tree, and `settings.embedding_provider` was read by zero
lines of code. Every "semantic" search was signed bag-of-words hashing — "car"
and "automobile" scored zero similarity. This sat under document RAG, memory
ranking (`memory_ranking_similarity_weight: 0.55`), and 30% of attribution's
`support()` blend. Fixed by adding `OpenAIEmbeddingProvider` and a real
`build_embedding_provider()` factory, defaulting to `auto` (OpenAI when a key
is present, hash with a loud warning otherwise).

`text-embedding-3-small` is requested at 384 dimensions via the `dimensions`
parameter rather than truncated locally — the `vector(384)` column and its HNSW
index are unchanged, so adopting real embeddings needs **no schema migration**.
Existing rows are dimensionally valid but semantically stale; re-embed them
with `python scripts/reindex_embeddings.py`.

**Removed.** Each of these was verified unreferenced before deletion:

| Removed | Why |
|---|---|
| Typed-memory taxonomy (`base`/`episodic`/`semantic`/`procedural`/`store`/`service`/`types`) | ~620 LOC, a second memory system nothing outside the package imported |
| `routers/memory_pipeline.py` + its 9 schemas | 4 endpoints, zero frontend callers; the pipeline is already invoked internally by `base_agent` |
| `app/integrations/` | 199 LOC connector layer with no integrations built on it |
| Neo4j + Weaviate (compose, config, docs) | Ran as containers with volumes and appeared in the architecture diagram; **no driver was ever declared and no code connected to them** |
| Prometheus + Grafana containers | `/metrics` still ships — the scraper and dashboard did not earn two containers pre-launch |
| `infra/k8s/` (9 manifests) | Described the single-instance topology compose already provides |

**Kept, against the audit's initial call.** `core/leader.py` is load-bearing —
`attribution/trainer.py` holds the cluster lock through it. `POST /agents/query`
(non-streaming) stays: it carries the integration coverage for the whole
agent → memory → attribution path, and is the programmatic entry point that
does not require SSE parsing.

Docs corrected in the same pass: the README advertised LangGraph, LangChain,
and LiteLLM (none are dependencies — LLM calls are raw `httpx`) and a "Quantum"
backend module that does not exist.

**Client persistence collapsed onto the API.** `lib/sessions.ts` kept an
IndexedDB copy of every conversation, mirrored each mutation behind a
`sessionsApiAvailable()` probe, and reconciled the two with a latest-wins
merge plus orphan pruning — roughly 400 lines guarding endpoints that had
shipped weeks earlier. Both probes still reported the API missing in their
comments. Removed, along with `lib/idb.ts` and the `documentRegistry`
localStorage shim that made a user's knowledge library look empty on any
second device. The e2e mock now serves the sessions and documents endpoints
instead of 404ing them to force the fallback path.

**Groundedness moved into the answer.** `GroundedAnswer` renders each measured
claim as its own span, banded by support: solid where the evidence is strong,
amber where thin, red-dotted where nothing retrieved backs it. Hovering states
the counterfactual in words — *"removing it would drop this sentence's support
from 0.82 to 0.21"*. The toggle reports the unsupported count without being
opened. All of this data already existed; it was one click away in a panel
nobody opened. Rendered as plain text rather than markdown, because claim
spans are character offsets into the raw answer and markdown rewrites them —
a grounding view that highlights the wrong sentence is worse than none, so
markdown stays the default and this is the toggle.

**Evidence-gated refusal already shipped.** The audit listed it as new work.
It is not: `build_grounded_prompt()` has refused document-scoped queries with
no retrieved context since the Phase 4 follow-ups, with five tests pinning the
exact wording. The audit item was written without reading it closely enough.
What was genuinely missing was the *post-hoc* half — surfacing measured
unsupported claims after the fact — which the grounding toggle now does.

Verified: 232 backend tests, 16 e2e tests, `tsc --noEmit` clean, ruff and
ESLint clean. mypy 60 errors — down from 64, none in changed files.

## Production hardening — 2026-08-07

A follow-up pass closed the deployment blockers the 2026-08-06 audit left
open, scoped strictly to what blocks a real deployment — no product features.

**Security.** `SecurityHeadersMiddleware` adds HSTS, `X-Content-Type-Options`,
`X-Frame-Options`, `Referrer-Policy`, and a locked-down `Permissions-Policy`
to every response. `JWT_SECRET`'s minimum rose from 16 to 32 characters,
matching what `.env.example` already told people to use. `GET /metrics`
accepts an optional `METRICS_TOKEN` bearer-token gate (open by default, for
container-internal scraping). `app/core/audit.record()` — built during Phase
9 groundwork but never called from anywhere — is now wired into
register/login/logout/refresh and every workspace create/update/delete/
membership/role-change endpoint, each write landing in the same transaction
as the change it records.

**Refresh-token revocation.** New `app/core/token_revocation`: a Redis
denylist keyed by JWT `jti`, fail-open and circuit-broken like the existing
rate limiter and cache (a Redis outage narrows the revocation window rather
than locking out every user). `POST /auth/logout` now actually does
something — it revokes the supplied refresh token — and the frontend's
`logout()` now actually calls it (previously client-side only; the backend
endpoint existed but nothing invoked it).

**Embeddings fail loudly instead of silently degrading.**
`build_embedding_provider()` used to log a warning and keep going whenever
`EMBEDDING_PROVIDER=auto` resolved to the non-semantic hash provider. It now
raises in `staging`/`production` — dev/test still boot keyless, and an
explicit `EMBEDDING_PROVIDER=local` is honoured everywhere as a deliberate
choice, not a silent accident. `main.py`'s `lifespan` calls it once at
startup so a misconfigured deployment fails at boot, not on the first RAG
request.

**Infrastructure.** New `docker-compose.prod.yml` adds Caddy for TLS
termination (automatic Let's Encrypt via a `DOMAIN` env var — the one thing
this repo cannot supply for you: a real domain with DNS pointed at the host).
`docker-compose.yml`'s `postgres`/`redis`/`api`/`web` now bind to `127.0.0.1`
by default rather than `0.0.0.0`, since Compose concatenates `ports:` across
`-f` files instead of letting an overlay retract them — the base file had to
change for the proxy to mean anything.

**Docker/dependency hygiene.** `apps/api/Dockerfile` now runs as a non-root
user and installs from a new `requirements.lock.txt` (exact pins) instead of
re-deriving an unpinned list from `pyproject.toml` on every build.
`apps/web/Dockerfile` switched `npm install` → `npm ci`, which immediately
surfaced a genuine, pre-existing bug: `apps/web/package-lock.json` didn't
satisfy `apps/web/package.json` (missing transitive entries, and React
resolving to 18.3.1 against a `"react": "19"` declaration). Repaired by
regenerating the lockfile standalone. `npm install` had been tolerating this
silently; anyone's first clean `npm ci` — this repo's own frontend CI runs
one — would have hit it.

Verified live: brought up the full `docker-compose.prod.yml` stack (fresh
image builds, real Postgres/Redis/Caddy) and exercised it end-to-end over
HTTPS — register, login, logout-then-refresh-rejected (revocation working
against real Redis, not a test double), document upload, hybrid vector
search, and a grounded agent answer with citation. `audit_log` rows
confirmed written. Backend test count grew from 232 to 243; ruff and mypy
clean on every touched file, `tsc`/ESLint/`next build` clean, 16/16 e2e
tests pass.

## Release engineering — 2026-08-08

The hardening pass made the application deployable. This one made deploying
it repeatable, and fixed the checks that were reporting success without
checking anything.

**Three CI steps gated nothing.** `mypy app || true` could not fail, under a
comment that still read *"non-blocking during Phase 1; tighten in Phase 2"*
with the repo at Phase 9. The 16 Playwright tests ran only on developer
machines. And nothing compared `requirements.lock.txt` against
`pyproject.toml`, even though the Docker image installs the first and CI
installed the second — the same blind spot that let `apps/web/package-lock.json`
drift until the first `npm ci` failed.

All three now gate. mypy runs through `scripts/mypy_gate.py`, which permits
the 60-error baseline and fails on any increase — and on a *decrease* too,
printing the number to pin, so a cleanup can't quietly leave headroom for the
next regression. The lockfile job installs from the lock alone and runs
`pip check`.

Backend CI was also red on arrival: the audit-logging commits landed
unformatted and `ruff format --check` is a blocking step.

**CD.** `docker.yml` built images and discarded them (`push: false`), with
DEPLOYMENT.md telling readers to wire publishing up themselves — so "CI/CD"
was an exit criterion nothing satisfied. Images now publish to GHCR, and
`deploy.yml` pulls them onto the host over SSH: same revision as the images,
`--no-build` so Compose can't decide to build Next.js on the production box,
health-gated, with an external check afterwards because the container-local
one passes with DNS, TLS, or the proxy broken.

The web image refuses to publish unless `NEXT_PUBLIC_API_URL` is configured.
Next.js inlines `NEXT_PUBLIC_*` at build time, so an image built against the
localhost default starts perfectly and fails every API call in the browser.
Better to fail the build.

**Two latent bugs surfaced on the way.**

`apps/api/.gitignore` contained a single `*`. Tracked files kept tracking, so
nothing looked wrong, but every *new* backend file was silently dropped by
`git add` — no warning, no `git status` entry. A `python -m venv apps/api`
(instead of `apps/api/.venv`) had left it there, along with `Lib/`,
`pyvenv.cfg`, and — Windows paths being case-insensitive — its `Scripts/`
merged into the real `scripts/` source directory. Replaced with targeted
rules and committed, so it cannot silently revert.

Caddy never routed `/health`. The liveness probe is mounted on the app root
rather than under `/api/v1`, so `handle /api/*` missed it and any external
uptime check would have been answered by Next.js with a 404. `/ready` stays
internal — it reports per-dependency reachability, which is not the
internet's business.

`scripts/verify.ps1` was also batch script under a PowerShell extension,
referenced by nothing and describing itself as `bootstrap.bat` in its own
header. Renamed to match.

**Still open, deliberately.**

- Phase 6's benchmark table is still empty for the same honest reason as
  before: it needs live traffic and a promoted weight set. Deploying is what
  unblocks it.
- **Phase 9's "monitoring & alerts" is half-delivered, and the phase row now
  says so.** What ships is the `/metrics` endpoint — Prometheus format,
  requests/s, p95 latency, in-flight requests, and `METRICS_TOKEN` bearer auth
  once the port is reachable from anywhere the scraper isn't. What does not
  ship is everything downstream of it: no scraper, no dashboard, and **no
  alerting of any kind** — no rules, no routing, nothing that pages anyone.
  The Prometheus + Grafana containers were removed on 2026-08-06 (see the MVP
  scope reduction above) on the argument that every host already has somewhere
  to send a standard endpoint; that argument covers the scraper and dashboard,
  but it was never an argument for having no alerts, and the exit criterion
  was ticked as though it were. An operator pointing their own Prometheus at
  `/metrics` still has to write every rule themselves. DEPLOYMENT.md's
  "Observability" section has always described this accurately.

## Compliance/safety layer — 2026-08-08

Closed the one item the release-engineering pass named as open: Phase 9's
compliance/safety layer. Three pieces, each scoped narrowly and honestly
rather than claimed as more than it is.

**Content safety.** `app/agents/safety.py` runs a deterministic, rule-based
check (ADR 0006: code over prompts for testable behaviour) on every
generated answer in `BaseAgent.run()`, before it is stored to memory or
returned. A match in a small set of severe categories (self-harm
facilitation, weapons/explosives instructions, sexualised content involving
minors) raises `ContentSafetyError` and aborts the run — no memory write, no
response. A narrower, lower-severity category (profanity) is allowed through
with `flagged`/`flagged_categories` attached to `AgentRunResult` and the
`/agents/query` response, and a new `moderation` SSE event (see
`docs/SSE_PROTOCOL.md`). This is a floor, not a moderation model: it will
miss paraphrases and non-English text, and false positives are possible in
the covered categories. Swapping in a real classifier later replaces
`assess_content()`'s body only — every call site treats the verdict as
opaque.

**PII detection/redaction.** `app/core/pii.py` is a shared, regex-based
detector (email, phone, SSN, credit card — the last Luhn-validated so a
random 16-digit id isn't over-redacted) wired into both compliance surfaces
the roadmap named: `DocumentTextExtractor.extract()`
(`app/rag/ingestion/extractors.py`) redacts before text is chunked and
embedded, and `PersistentMemoryService.create_memory()`/`update_memory()`
(`app/memory/persistent.py`) redacts before content is embedded and stored.
Redacting before embedding, not just before storage, matters: PII baked into
a vector is still recoverable via similarity search even if the stored text
is scrubbed. Both call sites record what was redacted in metadata
(`pii_redacted`, `pii_categories`) rather than redacting silently. Gated by
`PII_REDACTION_ENABLED` (default on). Like the safety layer, this catches
structured PII reliably and says nothing about free-text disclosures that
don't match one of the four patterns.

**Data retention/export.** New `app/api/routers/admin.py`, admin-only
(`RequireAdmin`): `GET /admin/users/{id}/export` returns everything the
platform holds about one user (chat sessions/messages, memories, documents
with chunk text) as a single payload; `DELETE /admin/users/{id}` hard-deletes
it — chat history, memories, documents (and their chunks/embeddings), and
workspace memberships, then the user row, all by explicit `DELETE` statements
scoped to the target's id rather than relying on the database's `ON DELETE`
behaviour. That choice mirrors what `test_audit.py` already documents:
SQLite (this suite's test database) doesn't enforce `FOREIGN KEY` cascades,
so a hard-delete that depended on them would pass in CI and leave orphans in
a SQLite deployment. Both operations audit-log in the same transaction as
the change, following `app/core/audit.py`'s existing pattern — export
records who exported whom and how much; delete records the deleted user's
email (denormalised, same reasoning as `AuditLog.actor_email`) and a
per-table row count. An admin cannot hard-delete their own account through
this endpoint.

Verified: 280 backend tests (up from 243 — the three new test files add 37
collected cases), `python scripts/mypy_gate.py`
still at the 60-error baseline (zero net-new errors — a few new lines hit
the same pre-existing mypy/SQLAlchemy stub gaps as `app/memory/persistent.py`
and `app/rag/retrieval/service.py`, isolated behind one `# type: ignore` each
rather than left scattered), ruff check and format clean.

**Frontend, 2026-08-09 (commit `78ade7a`).** The three pieces above shipped
with nothing in the UI consuming any of them: flagged answers rendered
identically to clean ones, and the export/hard-delete endpoints had no caller
but `curl`. A compliance control nobody can see or reach is not a delivered
compliance control, so this closes that gap.

| Surface | What landed |
|---|---|
| Chat | `moderation` SSE events and `AgentQueryResponse.flagged` flow through `api-client` → `chat-store` → `use-agent-stream` → `StoredMessage` into a "Flagged" badge on the assistant message, mirroring the existing "Stopped" badge; the tooltip names the matched categories |
| Settings | Admin-only section calling `GET`/`DELETE /admin/users/{id}` — export downloads the data-subject payload as `nexus-export-<id>.json`, hard-delete requires typing `DELETE` to confirm, mirroring the existing "Forget all memories" danger-zone pattern |
| e2e | `mockApi()` gained an `asAdmin` option; `admin.spec.ts` covers the section staying hidden for non-admins, export, and hard-delete (3 tests, bringing e2e to 19) |

Two limits worth stating rather than discovering later. **Hiding the Admin
section is presentation, not access control** — it keys off `user.role` in the
browser, and the only real enforcement is `RequireAdmin` on the server; the
endpoints are as safe as they were, but nobody should read the hidden nav item
as a second lock. And **there is no user picker**: the operator pastes a user
id into the field directly, because no admin user-search endpoint exists and
inventing one was out of scope for a UI-wiring pass. That is a deliberate
rough edge, not an oversight — it makes the destructive path require knowing
exactly whose id you typed.

Verified: `tsc --noEmit` and `next lint` clean, `admin.spec.ts` 3/3. Backend
untouched by this commit.

## Note on phase numbering

Phase 6 was originally scoped as *Multi-Agent Collaboration*. What was actually
built under that number is causal attribution and self-recalibrating retrieval
(see [ADR-0004](adr/0004-causal-attribution.md)); the `attribution` module and
its migrations carry "Phase 6" throughout. Autonomous delegating teams remain
unbuilt and are listed unnumbered above rather than quietly dropped — renumber
them when they are scheduled.

Phases 7-10 were reworked on 2026-08-03 to match the maintainer's
portfolio-level checklist (Horizon Features / Plugin Ecosystem /
Governance+Production), replacing an earlier draft that had Evaluation
Engine, Long-Horizon Execution, and a Quantum Research Engine phase. Those
three ideas weren't started and had no code or ADR backing them, so they were
dropped rather than merged in; revisit if they come back into scope.
