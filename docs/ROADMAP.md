# Roadmap

| Phase | Theme | Exit criteria | Status |
|-------|-------|---------------|--------|
| 1 | Foundation | User can sign in and reach a dashboard | Shipped |
| 2 | Core AI Platform | Agents collaborate on a research task | Shipped |
| 3 | Memory System | Agents persist and reuse prior work | Shipped |
| 4 | Advanced RAG | Fact-grounded retrieval with citations | Shipped |
| 5 | Research Workspace | Visual task canvas, agent graph, workspace sharing | Shipped |
| 6 | Causal Attribution ("The Wedge") | Answers say which source caused which claim; ranking refits from measured outcomes | Code shipped (4/4); benchmark unrun |
| — | Multi-Agent Collaboration | Autonomous delegating teams, reputation, failure recovery | Not started |
| 7 | Horizon Features (Scale Layer) | Plugin/tool-runtime decision, external tool marketplace design, API integrations layer, caching, load balancing, rate limiting | Shipped |
| 8 | Plugin Ecosystem | Plugin SDK, sandboxed execution, secure API layer, plugin registry, developer onboarding, example plugins | Partial — registry shipped, WASM sandbox and SDK not built |
| 9 | Governance + Production | Security hardening, audit logging, compliance/safety layer, MVP release, CI/CD, monitoring & alerts | Not started |

Each phase is delivered incrementally; the project is runnable after every phase.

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
| Load balancing | `app/core/leader.py` — cluster leader lock; removes the Phase 6 "one worker only" runbook step |
| Plugin/tool-runtime decision | [ADR-0005](adr/0005-plugin-tool-runtime.md) — WASM default, remote HTTP second, in-process first-party only |
| Tool marketplace design | [ADR-0006](adr/0006-tool-marketplace.md) — curated registry, pinned versions, per-host capabilities |

Carry forward into Phase 8:

- **ADR-0006's decisions were chosen to be reversible**, not to be permanently
  right — curated can open up later, an open registry cannot be closed. Two
  points remain genuinely unknown (review throughput, and whether read/write is
  the right capability axis); both need real submissions to settle.
- **Load balancing is application-level only.** The app is now safe to run as
  multiple replicas; no LB, ingress, or autoscaling configuration ships with
  it, and `DEPLOYMENT.md` describes a single-instance topology.

## Phase 8 status

| Item | State |
|---|---|
| Plugin registry | Shipped — `models/plugin.py`, migration `0011`, `routers/plugins.py` |
| Secure API layer | Shipped — per-host capabilities, grant subset enforcement, re-consent on escalation |
| Sandboxed execution | **Not built** — `WasmRuntime` raises `RuntimeUnavailable`; needs a Wasmtime/Extism host |
| Plugin SDK | **Not built** — no scaffolding or local test harness |
| Developer onboarding | Shipped — [PLUGIN_DEVELOPMENT.md](PLUGIN_DEVELOPMENT.md) |
| Example plugins | **Not built** — blocked on the SDK and artifact storage |

The registry and its authorization model are complete and tested (72 tests
across manifest, runtime, and API). What is missing is the sandbox that makes
`wasm` — the *intended default runtime for untrusted code* — actually usable.
Until then only `remote` plugins execute, and those are isolated by the network
rather than by a sandbox.

Also missing: artifact storage. The registry records a digest but does not host
the module, so there is nowhere for a WASM plugin to be uploaded to.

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
