# Phase 6 benchmark — does recalibration actually improve retrieval?

> **Historical.** The recalibration loop and this benchmark endpoint were removed
> on 2026-12-19. The first run found 1 improvement in 20 runs and 19 unchanged.
> Kept as the record of that result.

Phase 6 estimates which retrieved passages support an answer, learns ranking
weights from those measurements, and can apply them to live retrieval.
That chain is only worth having if the ranking genuinely improved. This is how
that gets checked, and what the check is and is not evidence of.

## What is measured

Every completed attribution run is replayed: the chunks it retrieved are
re-scored under the currently active weight set, and the resulting order is
compared against the order that turn actually saw. Both orderings are scored
against the same labels, derived from how well a passage supports a claim
alone and how much its removal lowers the support score. The model does not
generate a second answer with that passage removed.

| Metric | Meaning | Direction |
|---|---|---|
| `precision_at_k` | Share of the reachable top *k* that causally contributed | higher better |
| `mrr` | Mean reciprocal rank of the first causal chunk | higher better |
| `mean_contributor_rank` | Average position of causal chunks | lower better |

Averages are computed per run, then across runs, so one turn with many
retrievals cannot dominate. `precision_at_k` uses `min(k, len(retrievals))` as
its denominator: a run with three retrieved chunks can never fill a top-5, and
scoring it against 5 would understate it.

Runs with no causal edges are skipped and reported as `runs_skipped` — with
nothing to find, both orderings score identically and including them would only
pull every number toward the middle.

## How to run it

Requires an admin account. Read-only, deterministic, and makes no model calls,
so it is safe to run against production as often as you like.

```bash
curl -s -H "Authorization: Bearer $TOKEN" "$API/api/v1/attribution/recalibration/benchmark?top_k=5"
```

Response shape is `BenchmarkOut` (see [API_CONTRACTS.md](API_CONTRACTS.md)).
The fields to read first are `precision_delta`, `mrr_delta`, and the
`runs_improved` / `runs_regressed` split.

### Restrict a benchmark to one experiment

Record the server `message_id` returned by each query or SSE envelope. Pass the
IDs as repeated query parameters, up to 400 IDs per request.

```bash
curl -fsSG -H "Authorization: Bearer $TOKEN" \
  --data-urlencode "message_id=$FIRST_ID" --data-urlencode "message_id=$SECOND_ID" \
  "$API/api/v1/attribution/recalibration/benchmark"
```

Without a filter the endpoint counts **all completed runs**. Compare
`messages_measured` with the number of distinct requested IDs. A positive
`messages_missing` indicates requested turns without a completed measurement.
Background capture may still be running. A measurement can also fail or be
skipped if the worker reaches `ATTRIBUTION_MAX_PENDING` (default 128 including
active jobs). Each worker runs up to `ATTRIBUTION_CONCURRENCY` captures at once
(default 2), capped at half the configured pool size with a minimum of one.

`runs_evaluated + runs_skipped` counts measurements. A message measured more
than once contributes multiple runs. The 2026-08-15 notes record 39 generated
turns and 59 completed runs. The original IDs are unavailable here, so the
origin of the extra 20 runs remains unverified.

## Results

Generating these requires real traffic: attribution capture enabled
(`ATTRIBUTION_ENABLED=true`, the default), enough completed turns to clear
`RECALIBRATION_MIN_SAMPLES`, and at least one promoted weight set. Until a
deployment has accumulated that, the endpoint correctly reports
`applied: false` with baseline and recalibrated scores identical.

Record results here as they are gathered, with the sample size alongside —
a delta over 40 runs is an anecdote, not a result:

| Date | Runs | Weights | precision@5 before → after | MRR before → after | Improved / regressed |
|---|---|---|---|---|---|
| 2026-08-15 | 20 | v3 | 0.6325 → 0.6425 | 0.975 → 0.975 | 1 improved / 0 regressed / 19 unchanged |

**Read these numbers with two caveats.** The corpus was synthetic: ten
AI-authored documents on RAG and retrieval topics, written for this benchmark
rather than drawn from real user data. Retrieving from a corpus authored to be
retrievable is closer to a best case than to production traffic, and the
absolute scores should be read in that light. The sample is also small — 20
evaluated runs, of which only one showed measurable improvement and 19 were
unchanged. A `precision@5` gain of 0.01 with `mrr_delta` at exactly zero is a
real signal that the loop functions end to end, not yet a strong one. Treat it
as evidence the machinery works, and re-run against a real corpus at a larger
sample before quoting it as a quality result.

The behaviour of the harness itself *is* verified, on synthetic runs where the
correct answer is known by construction — see
`apps/api/tests/test_attribution_benchmark.py`. Those tests pin that it detects
a real improvement, reports a real regression as negative, and refuses to claim
a win when nothing has been trained.

## What this is not evidence of

Three limits, all of which matter when quoting these numbers:

1. **The labels are self-generated.** They come from the same attribution
   engine whose output trained the weights. A systematic error in claim
   decomposition or counterfactual scoring would be invisible here — the
   benchmark would happily report that the ranker got better at reproducing a
   flawed signal. This measures internal consistency of the loop, not truth.

2. **Only re-ranking is scored.** The benchmark reorders chunks that retrieval
   already returned. Evidence the original retrieval missed entirely cannot be
   recovered, so these numbers are an upper bound on what re-ranking alone can
   fix. A recall problem will not show up here at all.

3. **It is retrospective.** Replaying past turns under current weights is not
   the same as those weights having been live at the time — the corpus, the
   documents, and the priors have all moved since. Treat it as a strong
   indicator, not as an A/B result. An actual A/B test would require serving
   both rankers concurrently, which Phase 6 does not do.

An honest summary of what a positive result supports: *the weights learned from
measured causal outcomes rank those same measured outcomes better than the
similarity prior did.* That is a real and useful claim. It is narrower than
"retrieval quality improved".
