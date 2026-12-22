# Nexus model gateway

An OpenAI-compatible gateway in front of self-hosted model servers (Ollama,
llama.cpp, or anything speaking `/v1/chat/completions`). Nexus's API sends
every completion here when `LLM_PROVIDER=gateway`.

What it does per request:

1. **Admission.** Each backend has `max_concurrency` generation slots and a
   bounded FIFO queue of `max_queue`. A request that finds both full is not
   queued there; when every candidate is full the gateway answers `429` with
   `Retry-After: 1` instead of letting latency grow without bound.
2. **Routing.** Among healthy backends serving the requested model or alias,
   `least_latency` (default) picks the lowest expected wait:
   `(outstanding + 1) / slots × moving-average request time`. `priority`
   uses a fixed order and only spills over when the preferred backend is full
   or failing.
3. **Health.** A background probe (`/api/tags` for Ollama, `/health` for
   llama.cpp, `/v1/models` otherwise) and failed requests both count;
   `unhealthy_after` consecutive failures take a backend out of rotation and
   one success brings it back.
4. **Fallback.** The gateway always streams from upstream. Until the first
   token reaches the caller, a connection error, 5xx, 408/429 or a missed
   first-token deadline moves the request to the next candidate. After that
   the request is committed: a mid-stream failure ends the response with an
   in-band error rather than restarting it, so a caller never receives two
   different beginnings. 4xx errors are returned as-is and never retried.
5. **Measurement.** Queue wait, time to first token and decode speed are
   recorded separately (they point at different fixes) and returned as
   `x-gateway-queue-ms`, `x-gateway-ttft-ms` and
   `x-gateway-tokens-per-second` headers.

## Endpoints

| Path | Purpose |
|---|---|
| `POST /v1/chat/completions` | Stream or single reply, OpenAI wire format |
| `GET /v1/models` | Every model name and alias served |
| `GET /healthz` | Process liveness |
| `GET /readyz` | 200 while at least one backend is in rotation |
| `GET /status` | Per-backend health, in-flight, queued, mean request time |
| `GET /metrics` | Prometheus |

Metrics: `gateway_requests_total{backend,outcome}`,
`gateway_queue_wait_seconds`, `gateway_time_to_first_token_seconds`,
`gateway_tokens_per_second`, `gateway_completion_tokens_total`,
`gateway_queue_depth`, `gateway_in_flight`, `gateway_backend_healthy`,
`gateway_fallbacks_total{from_backend,reason}`, `gateway_rejected_total{reason}`.

## Configuration

All settings are `GATEWAY_*` environment variables (see `gateway/config.py`).

```bash
GATEWAY_BACKENDS='[
  {"name":"ollama","kind":"ollama","url":"http://ollama:11434",
   "model":"qwen3:4b-instruct-2507-q4_K_M","aliases":["default"],
   "max_concurrency":1,"max_queue":6,"priority":0},
  {"name":"llamacpp","kind":"llamacpp","url":"http://llamacpp:8080",
   "model":"qwen3-4b","aliases":["default"],"max_concurrency":1,"max_queue":6,"priority":1}
]'
GATEWAY_ROUTING=least_latency      # or priority
GATEWAY_QUEUE_TIMEOUT_SECONDS=30
GATEWAY_FIRST_TOKEN_TIMEOUT_SECONDS=120
GATEWAY_API_KEY=                   # optional bearer token for callers
```

Keep `GATEWAY_QUEUE_TIMEOUT_SECONDS` below the API's
`PROVIDER_DEADLINE_SECONDS`, or the API gives up before the gateway does.

## Development

```bash
cd apps/gateway
python -m venv .venv && .venv/bin/pip install -c requirements.lock.txt -e ".[dev]"
.venv/bin/python -m pytest -q          # offline: backends are faked over httpx
.venv/bin/python -m ruff check gateway tests scripts && .venv/bin/python -m mypy gateway
GATEWAY_BACKENDS='[...]' .venv/bin/python -m gateway   # serves :8080
```

`scripts/loadtest.py` runs a closed-loop load test and reports p50/p95 queue
wait, time to first token and tokens per second.

## Measured on one laptop

Two backends serving the same Qwen3 4B Q4_K_M weights: Ollama (on the GPU,
about 56 tokens/s) and llama.cpp in a CPU-only container (about 11 tokens/s).
12 streaming requests, 6 concurrent clients, 64 max tokens. Full numbers in
[`docs/EVIDENCE.md`](../../docs/EVIDENCE.md#model-gateway).

| Routing | Wall time | Throughput | TTFT p50 / p95 |
|---|---|---|---|
| Strict priority (Ollama first) | 11.9 s | 61 tok/s | 4.9 / 5.0 s |
| Least outstanding requests | 23.7 s | 31 tok/s | 2.2 / 12.0 s |
| Least expected latency, warm | 12.3 s | 58 tok/s | 4.1 / 4.5 s |

Spreading by request count alone halved throughput, because the second
backend is five times slower. Weighting by measured request time keeps most
work on the fast backend and uses the slow one only when queueing costs more.
The first burst after a restart still spreads, because neither backend has
been measured yet.

Killing the primary backend (llama.cpp, priority routing) during a 10-request
run: the 8 requests that had not started were served by Ollama with no
errors. The one request already streaming ended with an in-band error after
19 tokens, as designed.
