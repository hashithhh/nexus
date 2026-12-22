"""Prometheus metrics exported at /metrics.

The three latency numbers that matter for a self-hosted model are kept apart,
because each points at a different fix:

* queue wait     — too few backend slots for the offered load (scale out);
* time to first token — prompt processing is slow (shorter context, faster
  hardware, smaller model);
* tokens per second   — decode speed (quantization, threads, model size).
"""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

_LATENCY_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8, 15, 30, 60, 120)

REQUESTS = Counter(
    "gateway_requests_total",
    "Chat requests by the backend that served them and their outcome.",
    ["backend", "outcome"],
)
QUEUE_WAIT = Histogram(
    "gateway_queue_wait_seconds",
    "Time a request waited for a backend slot.",
    ["backend"],
    buckets=_LATENCY_BUCKETS,
)
TTFT = Histogram(
    "gateway_time_to_first_token_seconds",
    "From sending the request upstream to the first generated token.",
    ["backend"],
    buckets=_LATENCY_BUCKETS,
)
TOKENS_PER_SECOND = Histogram(
    "gateway_tokens_per_second",
    "Decode speed: completion tokens after the first, per second.",
    ["backend"],
    buckets=(1, 2, 4, 6, 8, 12, 16, 24, 32, 48, 64, 128),
)
COMPLETION_TOKENS = Counter(
    "gateway_completion_tokens_total",
    "Completion tokens generated, by backend.",
    ["backend"],
)
QUEUE_DEPTH = Gauge(
    "gateway_queue_depth",
    "Requests waiting for a slot on this backend.",
    ["backend"],
)
IN_FLIGHT = Gauge(
    "gateway_in_flight",
    "Requests currently generating on this backend.",
    ["backend"],
)
BACKEND_HEALTHY = Gauge(
    "gateway_backend_healthy",
    "1 while the backend is in rotation, 0 while it is not.",
    ["backend"],
)
FALLBACKS = Counter(
    "gateway_fallbacks_total",
    "Requests moved to another backend before any token reached the caller.",
    ["from_backend", "reason"],
)
REJECTED = Counter(
    "gateway_rejected_total",
    "Requests refused without reaching any backend.",
    ["reason"],
)
