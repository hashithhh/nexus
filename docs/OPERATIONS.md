# Running and inspecting Nexus

Use a separate Compose project and fresh volumes when evaluating a different embedding model. The default stack remains PostgreSQL, Redis, FastAPI and Next.js. The overlays below are optional.

## Local semantic search

With your API virtual environment active, from the repository root run the following after setting up the root `.env`.

```bash
PYTHONPATH=apps/api python apps/api/scripts/fetch_semantic.py
docker compose -f docker-compose.yml -f docker-compose.semantic.yml up --build -d --wait
```

The overlay installs the extra locked dependencies and mounts verified ONNX files read-only. It selects 384-dimensional MiniLM and the small MS MARCO cross-encoder. Set `RAG_RERANKER_ENABLED` to false in the overlay for lexical reranking. The [offline experiment](EVIDENCE.md) did not establish an nDCG gain from reranking. A model change requires reindexing existing rows with `apps/api/scripts/reindex_embeddings.py` using the same settings. Do not mix vector spaces.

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

Stop the bridge with `systemctl --user stop nexus-model`. A transient user service needs starting again after a reboot. On a disposable stack, run `SMOKE_ORIGIN=http://127.0.0.1:3000 SMOKE_GENERATE=1 node apps/web/scripts/stack-smoke.mjs` with Playwright Chromium installed, or add `CHROME_CHANNEL=chrome` for system Chrome. The script creates a test account, queues a document, checks chat and evidence, and opens a workspace socket. Omit SMOKE_GENERATE to skip generation.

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
