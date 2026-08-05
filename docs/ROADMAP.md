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
| — | Plugin Ecosystem | Plugin SDK, sandboxed execution, plugin registry, marketplace | Withdrawn (see below) |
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

Carry forward:

- **Load balancing is application-level only.** The app is now safe to run as
  multiple replicas; no LB, ingress, or autoscaling configuration ships with
  it, and `DEPLOYMENT.md` describes a single-instance topology.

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
