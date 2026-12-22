# ADR-0004: Causal attribution and self-recalibrating retrieval

Date: 2026-08-03
Status: Accepted in part. The learned ranking (sections 4–7) was removed on
2026-12-19 after it showed no measured gain; see ROADMAP "Focus on document
evidence". Claim-level attribution remains.

## Context

Phase 4 gives answers citations: the chunks the retriever *fetched*. That is a
claim about correlation, not causation. A cited chunk may have contributed
nothing to the sentence it sits next to, and a sentence with no support at all
still renders as confidently as one that is fully grounded. Two consequences
follow:

- Users cannot tell a grounded sentence from an ungrounded one.
- Ranking never improves. Retrieval orders candidates by similarity — a *prior*
  about what should be useful — and nothing ever measures whether that prior
  was right.

We wanted the second property especially: a system that observes which
retrievals actually caused its own answers, and feeds that back into ranking.

## Decision

Measure causation per claim, off the request path, and use the measurements to
retrain retrieval ranking.

**1. Capture (`attribution/capture.py`, `scheduler.py`).** After a turn
completes, a fire-and-forget `asyncio` task on its own DB session snapshots the
query, the answer, and every retrieved chunk with its retrieval features
(vector / keyword / hybrid score, rank). Never awaited by the request, and every
failure is swallowed — attribution must not be able to break a turn.

**2. Causal analysis (`attribution/engine.py`, `claims.py`).** The answer is
decomposed into claims; for each claim, each retrieved chunk is scored by
counterfactual: **necessity** (support lost when the chunk is removed —
leave-one-out) and **sufficiency** (support the chunk provides alone). Edges
below `attribution_edge_min_causal_score` are noise and are not stored. A claim
whose support falls under `attribution_support_threshold` is marked
unsupported — the hallucination signal.

**3. Read API (`routers/attribution.py`).** `GET /attribution/{message_id}`
projects the stored measurement. It triggers no analysis, so reading is cheap.
Runs are owner-scoped and a foreign run reads as 404, so turn ids are not
enumerable.

**4. Learning (`attribution/recalibration.py`).** Every measured retrieval is a
labelled example: features → *did it causally contribute*. Logistic regression
by batch gradient descent (dependency-free; the data is small and
low-dimensional) produces a versioned `RetrievalWeightSet`, plus per-document
priors shrunk toward the global contribution rate so thin evidence cannot
dominate.

**5. Applying (`attribution/ranker.py`).** The learned probability is *blended*
with the existing score rather than replacing it, and is opt-in
(`recalibration_enabled`, default off). Untrained or disabled means ranking is
exactly Phase 3's.

**6. Triggering (`attribution/trainer.py`).** A lifespan-managed periodic loop
runs training on an interval, with an admin endpoint to force a round. Without
this the learner has no caller, no weight set is ever written, and step 5 is a
permanent no-op.

**7. Hysteresis (`recalibration.py`).** Ranking is live state, so a weight set
has to earn its way in. Each round fits on a train split and is judged against
the incumbent on held-out rows; it is promoted only if it wins by
`recalibration_promotion_margin`. Rejected sets are still versioned and stored —
the record of what was tried and refused is what makes a later regression
diagnosable. Retraining on unchanged data therefore does not move ranking.

**8. Replay (`attribution/replay.py`).** Re-scores a stored run's chunks under
current weights and diffs against the order that turn actually saw. Never
re-retrieves (the corpus has moved) and never re-analyzes claims (that would
cost model calls and add sampling noise to a verification tool). Deliberately
ignores `recalibration_enabled`, so weights can be inspected before being
switched on.

**9. Benchmark (`attribution/benchmark.py`).** Aggregates that replay over every
measured run into precision@k, MRR and mean contributor rank, before and after.
This is the milestone that decides whether the preceding eight were worth
building. Its limits are documented in [PHASE6_BENCHMARK.md](../PHASE6_BENCHMARK.md)
and are not incidental: the labels are self-generated, only re-ranking is
scored, and the comparison is retrospective rather than a true A/B.

## Consequences

- Answers can say *why* — which chunk caused which sentence — and can flag
  sentences nothing supports.
- Ranking is no longer a fixed prior; it is refit from measured outcomes.
- Two independent switches: `recalibration_training_enabled` (learn) and
  `recalibration_enabled` (act). A deployment can measure and train for weeks
  before letting any of it touch live ranking, and rollback is flipping the
  `active` flag on a weight-set row rather than retraining.
- Attribution costs LLM calls per turn, off the request path. It is gated by
  `attribution_enabled` and can be turned off wholesale.
- The web client had to start persisting the server's turn id
  (`chat_messages.server_message_id`, migration `0010`). Message ids are
  client-generated for offline-first sync, so they cannot address a
  server-side measurement.
- **Known limitation:** the training loop is per-process, so `API_WORKERS > 1`
  trains once per worker. Rounds are independent and the newest version wins,
  so results stay correct, but the work is duplicated — disable training on all
  but one worker, or drive it from the admin endpoint.
- Claim decomposition is heuristic. A badly split answer yields badly scoped
  claims, and the counterfactual scores inherit that error.

## Alternatives considered

- **Attention/gradient attribution.** Requires white-box model access; we call
  hosted APIs.
- **Asking the model which sources it used.** Self-report, not measurement —
  it cannot be checked and is exactly the signal we distrust.
- **On-request-path attribution.** Would make every answer pay for its own
  audit, roughly doubling latency for a feature most turns never open.
- **Celery/APScheduler for training.** A whole scheduler dependency for one
  periodic job; `asyncio` already carries the capture path.
