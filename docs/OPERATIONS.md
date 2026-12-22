# Running and inspecting Nexus

Use a separate Compose project and fresh volumes when evaluating a different embedding model. The default stack remains PostgreSQL, Redis, FastAPI and Next.js. The overlays below are optional.

## Configure the stack

From the repository root, copy `.env.example` to `.env`. Set `JWT_SECRET` to a fresh random value of at least 32 characters. The API rejects the example placeholder. For the default hosted setup, set `OPENAI_API_KEY` for both generation and search. To keep documents local, use [local generation](#local-generation) with [local search models](#local-models-for-search-and-claim-checks).

With Docker and Compose installed, run `docker compose up --build`. Register at [the web app](http://localhost:3000). The [API](http://localhost:8000) serves [interactive docs](http://localhost:8000/docs) and [Prometheus metrics](http://localhost:8000/metrics). The web, API, PostgreSQL and Redis ports bind to loopback by default. See [deployment](DEPLOYMENT.md) for the HTTPS reverse proxy in `docker-compose.prod.yml` before exposing the app publicly.

### Provider selection

Hosted generation uses the selected provider's key in the root `.env`. The supported variables are `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GROQ_API_KEY` and `TOGETHER_API_KEY`. Generation and embeddings are separate choices. With no hosted key or local generator, a development instance can ingest and retrieve documents. The stream can show retrieval events followed by an `error` when generation needs a missing key.

[Provider resolution](../apps/api/app/agents/base_agent.py) follows this order.

1. An explicit `LLM_PROVIDER` selects `openai`, `anthropic`, `groq`, `together`, `ollama` or [`gateway`](../apps/gateway/README.md).
2. Otherwise the model name supplies a hint. Names containing `claude` select Anthropic, `groq` or `together` select the matching service, and `gpt`, `o1-`, `o3-` or `davinci` select OpenAI.
3. Without a hint, a single configured hosted key selects its provider. Otherwise the default is OpenAI.

For example, set only `GROQ_API_KEY` and `DEFAULT_LLM_MODEL=llama-3.3-70b-versatile` to route that model to Groq. With several keys, add `LLM_PROVIDER=groq` to remove ambiguity.

### Embeddings and reindexing

`EMBEDDING_PROVIDER=auto` selects OpenAI when its key is present. The default model is `text-embedding-3-small`, requested at 384 dimensions. Without that key it uses the [local MiniLM model](#local-models-for-search-and-claim-checks) when its files are installed. With neither, development and test log `embedding_provider_degraded` and use deterministic word hashing, which cannot match synonyms. Staging and production refuse to start in that case. Explicit `local` selects hashing in any environment.

After changing the embedding model or provider, including adding the OpenAI key after hash ingestion, activate the API environment and run `python scripts/reindex_embeddings.py` from `apps/api` against the same database and settings. Use `--dry-run` to inspect stale rows. If using Lodestone, follow with `python scripts/sync_lodestone.py`. A change in vector width also needs a schema and index migration.

## Local development

Use Node.js 20 or newer and Python 3.12 or newer. The root install covers Turborepo and the web workspace. Create the Python environment inside `apps/api/.venv`. On Windows activate it with `.venv\Scripts\activate`.

```bash
npm install
cd apps/api
python -m venv .venv
source .venv/bin/activate
pip install -c requirements.lock.txt -e ".[dev]"
cd ../..
```

For development without Docker, point `DATABASE_URL` at a reachable PostgreSQL database with pgvector and `REDIS_URL` at Redis. In development, Docker-only database hostnames can trigger a local SQLite fallback outside containers. Queued uploads need PostgreSQL. Keep the API environment active for the workspace commands so Python tools are on the path.

```bash
npm run build       # API package check, then web build
npm run lint
npm run type-check
npm test            # workspace test scripts including the offline API gate
npm run dev         # Turbo starts FastAPI and Next.js in watch mode
```

The web app uses the Next.js App Router, TypeScript, Tailwind, Zustand and shadcn/ui. Its API types come from [OpenAPI](../apps/api/openapi.json). After changing a schema or route, run `python scripts/export_openapi.py` in `apps/api`, then `npm run gen:api` in `apps/web`. The async API uses Pydantic, SQLAlchemy and asyncpg. Model calls use HTTP via httpx.

## Migrations and testing

The API image runs migrations on startup. For a host install run `alembic upgrade head` from `apps/api` before starting the updated API. Revision `0014_message_flags` saves moderation labels for new messages. It cannot recover previous labels. See [database migrations](DEPLOYMENT.md#database-migrations) for deployment guidance.

Run these checks independently from the repository root. Playwright uses a mocked backend and runs separately from `npm test`.

```bash
(cd apps/api && pytest -q)
(cd apps/api && python -m evals.quality_gate)
(cd apps/web && npm run test:e2e)
bash apps/api/scripts/check_attribution.sh
```

Only the last command needs Docker. It starts disposable PostgreSQL with pgvector on loopback, applies migrations, rolls back three revisions and reapplies them. It checks worker recovery and runs 24 concurrent turns with two database connections and zero overflow. It verifies that all analyses complete and every connection returns to the pool. Synthetic text, a stub generator and hash embeddings isolate concurrency and accounting from answer quality. See [the recorded drill](EVIDENCE.md#a-pool-of-two-connections).

## Local models for search and claim checks

One download installs three small ONNX models that run on the CPU: MiniLM for search, a cross-encoder for reranking and an entailment model for claim checks. Every file is checked against a pinned hash.

With your API virtual environment active, from the repository root run the following after setting up the root `.env`.

```bash
PYTHONPATH=apps/api python apps/api/scripts/fetch_semantic.py
docker compose -f docker-compose.yml -f docker-compose.semantic.yml up --build -d --wait
```

For host-side MiniLM evaluations, also run `pip install -r requirements.semantic.lock.txt` in `apps/api`. The overlay installs the extra locked dependencies and mounts verified ONNX files read-only. It selects 384-dimensional MiniLM, the small MS MARCO cross-encoder and the entailment check. `CLAIM_CHECK=auto` uses the entailment model when it is installed and compares words otherwise. The compose overlay requires it. Set `RAG_RERANKER_ENABLED` to false in the overlay for lexical reranking. The [offline experiment](EVIDENCE.md) did not establish an nDCG gain from reranking. A model change requires reindexing existing rows with `apps/api/scripts/reindex_embeddings.py` using the same settings. Do not mix vector spaces.

## Local generation

The API supports an installed Ollama instruct model. For a host process, use `LLM_PROVIDER=ollama` and set `DEFAULT_LLM_MODEL` to the exact installed name. For Docker on Linux, keep Ollama bound to loopback. Bridge through a dedicated socket with a private parent directory. This passes access to the local model service to the API container.

```bash
export OLLAMA_MODEL='qwen3:4b-instruct-2507-q4_K_M'
export OLLAMA_SOCKET_DIR="$HOME/.local/state/nexus-model/bridge"
install -d -m 700 "$HOME/.local/state/nexus-model"
install -d -m 755 "$OLLAMA_SOCKET_DIR"
systemd-run --user --unit=nexus-model --property=Restart=on-failure \
  /usr/bin/socat "UNIX-LISTEN:$OLLAMA_SOCKET_DIR/ollama.sock,fork,mode=0666,unlink-early" TCP:127.0.0.1:11434
docker compose -f docker-compose.yml -f docker-compose.semantic.yml -f docker-compose.ollama.yml up -d --build --wait
```

Stop the bridge with `systemctl --user stop nexus-model`. A transient user service needs starting again after a reboot. On a disposable stack, run `SMOKE_ORIGIN=http://127.0.0.1:3000 SMOKE_GENERATE=1 node apps/web/scripts/stack-smoke.mjs` with Playwright Chromium installed, or add `CHROME_CHANNEL=chrome` for system Chrome. The script creates a test account, queues a document and checks job history, library visibility and settings. Setting `SMOKE_GENERATE=1` also checks chat and evidence. Omit it to skip generation.

## Worker recovery

**Activity → View history** shows the last 100 transitions in commit order for a job. The owner can read `GET /api/v1/jobs/{job_id}/events`. Unknown and other users’ jobs both return 404. A replacement worker means the previous lease expired. A slow worker can also cause this. Check processing time and lease configuration before diagnosing a crash. Retry resets the attempt counter.

Migration `0017_job_events` briefly blocks job writes while seeding one status snapshot per existing job. Allow time for that copy on large queues. PostgreSQL records subsequent transitions in the same transaction as the state or lease change. Deleting the job cascades to its events. The UI limits the response size, while the table retains all transitions for the job lifetime. Downgrading past 0017 drops history.

Activity shows the latest 50 jobs for the current account. POST a multipart file to `/api/v1/jobs/ingest` with a UUID `Idempotency-Key`. Keep the same key and bytes when retrying an uncertain submission. Reusing the key with different bytes yields 409. Synchronous uploads remain available. A queued submission needs PostgreSQL and accepts up to 16 MiB and two million extracted characters. Extraction and configured redaction run before enqueue. The database stores extracted text until completion or cancellation. Dead letters retain it for retry. Cancel unwanted dead letters to discard that text.

Workers claim a ready row with SKIP LOCKED. The current lease must pass a row lock and deadline check to publish. A cancel or new lease fences old writes. Output and job completion commit together in PostgreSQL. External provider calls may repeat, and the optional external vector backend may retain orphan vectors after a rollback. The background answer snapshot can be lost before admission if the process exits or the queue fills.

Set JOB_WORKERS=0 to disable embedded workers and run `python -m app.services.jobs` separately against the same database and model configuration. The defaults allow 128 queued or running jobs per owner, four attempts and a 120-second lease. Check provider reachability, embedding model and lease duration before retrying exhausted work. On the job detail URL use POST suffixes `/retry` or `/cancel`.

## Provider controls

Each turn records an account-scoped usage row with its state, model attempts, reported tokens and duration. Activity sums today’s rows since midnight UTC and counts reported LLM tokens across generation and rewriting, excluding embeddings. Per-minute Redis limits protect the API; there is no daily turn quota or cost estimate.

A 502, 503 or 504 can trigger one jittered retry. A 429 does not repeat on the same provider. Configure both FALLBACK_PROVIDER and FALLBACK_MODEL only when the other provider may receive all of the same context. The same deadline covers both attempts. Three transient failures open a process-local provider breaker for 30 seconds, followed by a single probe. Ambiguous transport failures do not automatically repeat. A completed answer may be cached for replay only when STREAM_REPLAY_SECONDS is positive and Redis caching is enabled.

## Monitoring

Add `-f docker-compose.monitoring.yml` to the Compose command with strong, distinct METRICS_TOKEN and GRAFANA_PASSWORD values. Open [Grafana](http://127.0.0.1:13090/d/nexus-health), [Prometheus alerts](http://127.0.0.1:19090/alerts) and [Jaeger](http://127.0.0.1:16686). These interfaces bind to loopback. Grafana uses the admin username. Inspect target health before interpreting a quiet graph. Alert rules cover scrape failure, HTTP 5xx rate, dead letters, repeated lease expiry and model failures. Alert forwarding is outside this overlay. Streaming failures can occur after HTTP 200, so inspect model outcomes as well as request status. Keep tracing behind private access and review retention before using sensitive documents.

### Repeated lease expiry

`NexusRepeatedLeaseExpiry` warns when Prometheus estimates at least three reclaims for one job type in ten minutes and the condition persists for one minute. Check worker restarts, resource saturation and processing duration against the lease. Use the affected account’s job history for exact transitions. Scrapes can miss events and the default target covers the embedded API workers only. Separate worker processes need their own metrics exposure and scrape target.

Run the alert tests from the repository root with Docker.

```bash
docker run --rm --network none -v "$PWD/infra/monitoring:/rules:ro" -w /rules \
  --entrypoint /bin/promtool prom/prometheus:v3.5.0 test rules alerts.test.yml
```
