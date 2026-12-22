# Nexus engineering evidence

Some records name the revision they ran on. Those revisions come from private
development branches and are not in this repository.

## Kubernetes and KEDA

[Chart](../deploy/helm/nexus) · [Chart README](../deploy/helm/nexus/README.md) · [Burst samples](evidence/k8s/keda-burst.json)

The Helm chart runs workers as their own Deployment, scaled by a KEDA
`postgresql` trigger on queued plus running jobs. On a local kind cluster with
`maxReplicas: 4`, 100 ingest jobs uploaded through the API (8 at a time)
scaled workers from 0 to 1 in about 13 s and to 4 in about 22 s. All 100 jobs
completed in about 270 s, and workers were back at zero about 30 s after the
queue emptied, matching the 30 s cooldown (2026-12-19).

**What the first run found.** With four workers ingesting, the API stopped
accepting uploads after about 85, then failed its readiness probe and dropped
out of the Service. `pg_stat_activity` showed all 30 of its pooled
connections waiting in `SELECT … FROM users … FOR UPDATE`, the per-account
admission lock in `app/services/jobs.py::admit`. Every worker insert that
references the account (documents, chunks) takes `FOR KEY SHARE` on that
same row until it commits. `FOR UPDATE` conflicts with that and `FOR NO KEY
UPDATE` does not. With overlapping ingest transactions some worker always
held it, so admissions waited indefinitely, clients timed out and retried,
and each retry added another waiter until the pool was gone. One account's
background ingestion could take the whole API offline. No test caught it
because the suite runs on SQLite, which has no row locks.

The lock is now `FOR NO KEY UPDATE`, which still serializes admissions
against each other. The same burst then went through in 5.3 s with no
retries, the API stayed ready, and `running` never exceeded the worker
count. In the failing run it had reached 8: those were jobs whose 120 s
leases had expired while their workers waited on that lock.
`tests/test_job_admission.py` pins the lock mode by compiling the statement
for PostgreSQL.

The smoke test also found that KEDA could not resolve the in-cluster
Postgres. The operator runs in its own namespace, so the chart now writes
the fully qualified service name into the connection string KEDA uses.

## Quality gate

[Gate code](../apps/api/evals/quality_gate.py) · [Questions and documents](../apps/api/evals/golden.json) · [Offline baseline](../apps/api/evals/baseline.json) · [Live run](evidence/quality/live-qwen3-4b.json)

Backend CI runs 19 questions over five invented documents on every push and
pull request that touches the API: 14
answerable, 5 asking for something the documents do not contain. Each goes
through `ResearchAgent.run` with a database session, so query rewriting, hybrid
retrieval, the grounded prompt and the refusal rules all run. The claim scorer
behind per-claim evidence then scores each answer. For each answerable
question it also checks the original sentence and an invented off-topic
claim against the retrieved passages. When the sentence contains a number,
the gate changes the first one and checks that version too. One question
adds a second swap for a leading decimal. The gate counts a question as
passing the number check only if it flags every swap.
Any regression against the committed baseline fails the build.

CI checks claims by comparing words, so the build needs no model download. The
entailment check has its own [measurements](#claim-checks).

In CI the model is a deterministic extractive stand-in (the retrieved sentence
sharing the most terms with the question), so the gate catches regressions in
retrieval, prompting and scoring without model variance. The same command with
`--live` answers through the model gateway.

**What the first run found.** The evidence checker accepted every number swap:
"measured solar panel efficiency at 31 percent" scored as supported by a
passage saying 24 percent, because one changed term barely moves lexical
coverage or embedding similarity. Support is now scaled by the share of the
claim's numbers that appear in the credited passages, and a claim counts as
supported only if all of them appear. The number check went from passing 0 of 12 questions
to passing all 12, with every true sentence still accepted.

| Metric | Offline (CI) | Qwen3 4B live |
| --- | ---: | ---: |
| Source document retrieved | 14/14 | 14/14 |
| Answer contains every required fact | 13/14 | 14/14 |
| Answer claims scored as supported | 100% | 100% |
| Answerable questions refused | 0/14 | 0/14 |
| Unanswerable questions refused | 2/5 | 5/5 |
| True sentences accepted by the checker | 14/14 | 14/14 |
| Off-topic claims flagged | 13/14 | 13/14 |
| Questions with all number swaps flagged | 12/12 | 12/12 |

The live run used Qwen3 4B Q4_K_M on Ollama through the gateway, temperature 0,
median 1.5 s per answer. It was re-recorded on 2026-12-21 after the golden set
gained a leading-decimal number swap; every metric matched the 2026-12-19 run.
It predates the current answer rules. [Newer live runs](#follow-up-questions) use them. The offline stand-in refuses only when no
sentence shares two terms with the question, so its 2/5 measures the stand-in,
not Nexus. One off-topic claim ("The Basalt warehouse replaced its forklift
fleet with electric vehicles") still scores just above the 0.35 support
threshold because the retrieved passage shares "Basalt warehouse" with it.

This set is deliberately easy: short documents, one fact per question. It
guards against regressions; it does not show research quality on long or
conflicting sources, where small local models do much worse. Harder cases
belong in the same file.

```bash
cd apps/api
python -m evals.quality_gate                       # what CI runs
python -m evals.quality_gate --update-baseline     # accept an intended change
python -m evals.quality_gate --live --gateway-url http://127.0.0.1:8080 --verbose
```

## Claim checks

[Decision](adr/0008-entailment-claim-check.md) · [Held-out claims](../apps/api/evals/heldout2.json) · [Before](evidence/quality/heldout2-lexical.json) · [After](evidence/quality/heldout2-entailment.json) · SciFact [before](evidence/quality/scifact-claims-lexical.json) and [after](evidence/quality/scifact-claims-entailment.json)

The first checker compared words and embeddings, so it could not see a negation
or a swapped name. A small entailment model now gives the verdict.

**Held-out set.** 80 claims about five invented documents, two of which cover
the same subject in different years. 40 claims are true and 40 are false. The
set was committed before the checker ran on it. Each claim is checked against
the passages that its question retrieved.

| | Words and embeddings | Entailment model |
| --- | ---: | ---: |
| False claims flagged | 9/40 | **37/40** |
| True claims accepted | **37/40** | 34/40 |
| Accepted claims that are true | 37/68 | **34/37** |

| Kind of claim | Total | Flagged before | Flagged after |
| --- | ---: | ---: | ---: |
| Negation | 9 | 0 | 6 |
| Swapped roles | 8 | 0 | 8 |
| Changed number | 6 | 5 | 6 |
| Swapped name | 6 | 0 | 6 |
| Not in the document | 5 | 3 | 5 |
| Changed quantity word | 4 | 0 | 4 |
| Right fact, wrong document | 2 | 1 | 2 |
| True, names its document | 20 | 0 | 0 |
| True, reworded | 20 | 3 | 6 |

The three false claims it accepted are "The algae reached the intake in August
2023", "The gallery pays a fee for the loan" and "Visitors may take photographs
of the painting". Each one drops a "not" or "no" from the source.

The set ran twice. In the [first run](evidence/quality/heldout2-first-run.json)
the model saw each document's title, and it accepted 33 true claims. Using the
sample PDFs then showed that a file name matters too ("the brochure"), so the
name now has both parts. The false claims flagged stayed at 37. Without any
document name it accepted [only 16 true claims](evidence/quality/heldout2-no-titles.json).

An [earlier set](../apps/api/evals/heldout.json) of 100 claims gave 57 of 60
false claims flagged, against 14 [before](evidence/quality/heldout-before.json),
in its [single run](evidence/quality/heldout-after.json). Its mistakes were then
studied to find the document name fix, so it is no longer a test.

**SciFact.** 340 pairs from the dev split of
[SciFact](https://github.com/allenai/scifact): a real scientific claim, a paper
abstract and an expert label. Thresholds were chosen on a sample of the train
split only. The entailment model ran on the dev split twice, without and then
with the paper's title. The table shows the second run. The first accepted 7, 4
and 60 claims in the same three groups.

| | Words and embeddings | Entailment model |
| --- | ---: | ---: |
| Contradicted claims accepted | 56/71 | **6/71** |
| Unsettled claims accepted | 54/131 | **3/131** |
| Supported claims accepted | **116/138** | 63/138 |
| Accepted claims that are supported | 116/226 (51%) | **63/72 (88%)** |

**What this means.** "Supported" can be trusted far more often. The cost is
caution: more than half of the correct SciFact claims are left as "not
confirmed". The conflict flag is weaker. On the held-out set 28 of 29 were real
contradictions, but on SciFact only 28 of 48 were. The interface therefore says
"possible conflict" and quotes the sentence, so the reader decides.

The same author wrote the held-out documents, the claims and the checker's
rules. SciFact does not have that weakness. A check takes about 0.6 seconds per
claim on a laptop CPU, in a background worker.

The [40 older claims](../apps/api/evals/claim_probes.json) helped to choose the
model, so its result on them is not a test: all 30 false claims flagged and 8 of
10 paraphrases accepted ([hash](evidence/quality/claim-probes-hash.json),
[MiniLM](evidence/quality/claim-probes-minilm.json),
[entailment](evidence/quality/claim-probes-entailment.json)).

Run from `apps/api` with the
[local models](OPERATIONS.md#local-models-for-search-and-claim-checks) installed.

```bash
python -m evals.heldout --set heldout2 --out /tmp/heldout.json
python -m evals.scifact_claims --data <scifact/data> --split dev --check entailment
```

## Follow-up questions

A model used to rewrite every question before the search, and the rewrite
replaced the question. After another question, the rewrite sometimes asked about
the earlier subject, or was the sentence "I cannot find that information". The
search then missed a passage that was there.

Nexus now always searches the user's own words. The rewrite of a follow-up is
searched as well, and a first question needs no rewrite.

Qwen3 4B answered the 20 answerable and 5 unanswerable questions of the held-out
set, each asked straight after another question from the set. The two are often
about different documents, which makes this a hard case.

| | Before | After | First questions |
| --- | ---: | ---: | ---: |
| Correct passage retrieved | 15/20 | **20/20** | 20/20 |
| Answers with the required fact | 15/20 | **20/20** | 20/20 |
| Wrongly refused | 5/20 | **0/20** | 0/20 |
| Unanswerable questions refused | 5/5 | 5/5 | 5/5 |
| Sentences in answers marked as supported | 13/15 | 18/20 | 18/20 |

Raw runs: [before](evidence/quality/heldout2-live-follow-up-before.json),
[after](evidence/quality/heldout2-live-follow-up.json),
[first questions](evidence/quality/heldout2-live.json). The fault was found with
the sample PDFs, not with this set. The documents are short and each question
asks for one fact. See [long documents](#long-documents) for a harder test.

**Context size.** The prompt now holds up to 1,500 tokens of passages instead of
600. On the earlier held-out set this made no measurable difference: 20 of 20
facts and 5 of 5 refusals [before](evidence/quality/heldout-live-small-context.json)
and [after](evidence/quality/heldout-live-large-context.json). It is there for
longer documents.

```bash
python -m evals.heldout --live --follow-up --gateway-url http://127.0.0.1:8080
```

## Model gateway

Recorded on 2026-12-19 on one laptop (16 cores, 14 GiB). Two backends served the
same Qwen3 4B Q4_K_M weights behind the alias `default`: Ollama, which placed
the model on the GPU (about 56 tokens/s), and llama.cpp in a CPU-only container
with six threads (about 11 tokens/s). Each backend had one generation slot and
a queue of six. `apps/gateway/scripts/loadtest.py` sent 12 streaming requests
from 6 concurrent clients, 64 max tokens, and measured on the client.

| Routing | Served (Ollama / llama.cpp) | Wall time | Throughput | Queue p50 / p95 | TTFT p50 / p95 | Record |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Strict priority, Ollama first | 12 / 0 | 11.9 s | 61 tok/s | 4.8 / 5.0 s | 4.9 / 5.0 s | [priority.json](evidence/gateway/priority.json) |
| Least outstanding requests | 8 / 4 | 23.7 s | 31 tok/s | 2.2 / 11.8 s | 2.2 / 12.0 s | [least-outstanding.json](evidence/gateway/least-outstanding.json) |
| Least expected latency, warm | 10 / 2 | 12.3 s | 58 tok/s | 4.0 / 4.4 s | 4.1 / 4.5 s | [least-latency-warm.json](evidence/gateway/least-latency-warm.json) |

Balancing by request count halved throughput and more than doubled p95 time to
first token, because every request sent to the CPU backend took about six
seconds instead of one. The shipped policy weights outstanding work by each
backend's moving-average request time. Warm, it matched strict priority within
4% of throughput and improved p95 time to first token. Its first burst after a
restart (not tabulated) still sent 3 of 12 requests to llama.cpp, because
neither backend had been measured yet. Priority is the better choice when the
backends are known in advance to differ this much; least expected latency is
the default because it also handles backends of similar speed and adapts when
one slows down.

**Failover.** With llama.cpp as the priority backend, its container was killed
about six seconds into a 10-request run with three concurrent clients
([failover.json](evidence/gateway/failover.json)). One request had already
finished on llama.cpp. The request that was streaming at that moment ended with
an in-band `upstream_failed` error after 19 tokens; the gateway does not restart
an answer once tokens have reached the caller. The eight requests that had not
yet produced a token were served by Ollama with no client-visible error.

These runs measure the gateway's scheduling on shared hardware. They say
nothing about answer quality.

## Long documents

Five software licences, 17,699 words in total, with 19 questions that they
answer and five that they do not. The local 4B model answered, on 2026-12-22.

| Measure | Result |
| --- | ---: |
| Passage with the answer reached the model | 19/19 |
| Correct answers, read by hand | 17/19 |
| Correct answers, matched by spelling | 18/19 |
| Unanswerable questions refused | 4/5 |
| Sentences in answers marked as supported | 13/19 |

Both misses had the right passage. One answer was a refusal. The other quoted
the ten-line limit and then said there was none, so the spelling check counted
it as correct. The question that should have been refused was who wrote the
Mozilla Public License: the model named its steward. The checker confirmed none
of the four correct answers about the Apache licence, which is the caution
described under [claim checks](#claim-checks).

These licences are famous, so the model may know them already, and the person
who built Nexus wrote the questions. An earlier trial of the same questions,
which was not saved, gave 16 correct answers.
[Raw run](evidence/quality/long-documents-live.json).

```bash
python -m evals.long_documents --live --gateway-url http://127.0.0.1:8080
```

## Uploads in the background

The website used to hold the upload request open until every passage was
embedded. It now queues the work and checks on it. One 506 KB text file
(80,590 words), one run each on the same laptop, with real embeddings and
PostgreSQL (2026-12-22):

| Upload | Request held open | Document ready | Slowest other request meanwhile |
| --- | ---: | ---: | ---: |
| Direct | 6.40 s | 6.4 s | 113 ms |
| Queued | **0.10 s** | 6.7 s | 23 ms |

The document is not ready any sooner. The page is free while it is processed,
and the job survives a lost connection or a stopped worker.

## Worker crash recovery

The [recorded run](evidence/recovery.json) used a fresh PostgreSQL database, a five-second lease and local hash embeddings. A subprocess claimed one upload. The harness killed that process before ingestion, immediately tried to claim the job again and found it unavailable. A second worker polled every 200 ms until the lease expired. The test counted one document matching the submitted checksum and checked that a rolled-back cancellation left no history entry.

| Event | Time since first claim | Attempt |
| --- | ---: | ---: |
| First worker claimed the job | 0 s | 1 |
| Replacement reclaimed it | 5.013 s | 2 |
| Result saved | 5.052 s | 2 |

This is a single observation. The default lease is 120 seconds. Processing can repeat, including external provider calls. A separate stale-lease test checks that the old claimant loses permission to publish.

From the repository root with Docker and the backend environment installed, run

```bash
cd apps/api
source .venv/bin/activate
RECOVERY_REPORT=/tmp/nexus-recovery.json bash scripts/check_attribution.sh
```

Backend CI writes the duration to its step summary and retains the event report as `postgres-worker-recovery` for 14 days. The drill runs on disposable infrastructure with no worker-kill route in the app.

## A pool of two connections

A slow generation call should leave a database connection available to other requests. Both query endpoints commit before query rewriting and release the retrieval transaction before generation. Background evidence capture uses its own session. This shortens the time spent holding a connection at the cost of reading from separate snapshots.

Run `bash scripts/check_attribution.sh` inside `apps/api` with the virtual environment active and Docker available. The drill creates a disposable pgvector database, upgrades to head, reverses three revisions and upgrades again. It submits the same upload concurrently, rejects a conflicting payload, simulates a lost lease, checks a stale claim, retries a dead letter and cancels a running job. Then 24 concurrent turns use a 100 ms provider stub and hash embeddings. Two consumers drain the captured jobs. The message-scoped benchmark measured 24/24 with zero overflow and no checked-out connections at exit. This tests the database path independently of hosted provider latency.

## A shared-host load test

The 2026-12-19 Locust 2.48.0 run used loopback, one Uvicorn worker and a ten-connection PostgreSQL pool with zero overflow. 500 virtual users ramped at 25/s and waited 3–7 seconds between requests. They shared a synthetic account and 50 small text files, listing sessions, listing documents and searching for five results in a 2:1:2 mix. Hash embeddings, disabled Redis caching and disabled throttling keep this a read-path measurement. The host was a Ryzen 7 7735HS laptop with 16 logical CPUs running other build and evaluation work. The shorter run overlapped the first on a separate database.

| Run | Requests | Failed | Req/s | Median | p95 | p99 | Max |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [30 min, 5 s keep-alive](evidence/load/run_stats.csv) | 177,548 | 48 | 98.64 | 7 ms | 75 ms | 550 ms | 17.91 s |
| [6 min, 15 s keep-alive](evidence/tuned/run_stats.csv) | 35,072 | 0 | 97.47 | 6 ms | 81 ms | 760 ms | 4.68 s |

[29 resets and 19 remote disconnects](evidence/load/run_failures.csv) accounted for 0.027% of first-run requests. Five seconds falls inside the client wait range. The next build increased the keep-alive window. No failures were observed in the shorter run, but p95 and p99 worsened. The durations, host activity and builds differed, so this does not isolate a cause or establish a latency improvement. These are simulated readers, not 500 model generations or distinct customers. The first run began on 1ecc3b3 with uncommitted queue work in progress. The second used 2fada37. The CSV histories and recorded HEAD files are in [evidence](evidence/).

To repeat the workload on the current code, activate the API environment, install Locust separately and run from `apps/api`.

```bash
uv venv /tmp/nexus-driver
uv pip install --python /tmp/nexus-driver/bin/python locust==2.48.0
export LOCUST=/tmp/nexus-driver/bin/locust
OUT=/tmp/nexus-5 KEEPALIVE=5 DURATION=30m bash benchmarks/load.sh
OUT=/tmp/nexus-15 KEEPALIVE=15 DURATION=30m bash benchmarks/load.sh
```

Locust exits nonzero on failed requests. Retain failures when comparing runs.

## Retrieval quality

[Raw metrics, asset hashes and seed](evidence/scifact.json) · [Evaluation code](../apps/api/benchmarks/scifact.py)

The BEIR SciFact test split has 300 judged queries and 5,183 documents. Each query ranks the full corpus of titles and abstracts. BM25 tokenizes lowercase alphanumerics. Dense search uses exact normalized dot products, with quantized MiniLM truncated at 256 tokens. Reciprocal rank fusion uses k = 60. The optional cross-encoder reorders only the first 20 hybrid candidates. Binary relevance comes from positive qrels. Ties preserve input order.

| Ranking | nDCG@10 | Recall@10 | MRR@10 |
| --- | ---: | ---: | ---: |
| Hash | .2592 | .3606 | .2308 |
| BM25 | .6523 | .7757 | .6184 |
| MiniLM | .6538 | .7900 | .6148 |
| BM25 + hash | .4715 | .6100 | .4354 |
| BM25 + MiniLM | **.6805** | .8126 | **.6439** |
| Hybrid with reranking | .6786 | **.8179** | .6426 |

With 10,000 paired bootstrap draws over queries, hybrid minus BM25 nDCG@10 was +.0282 (95% interval +.0052 to +.0518). Hybrid minus MiniLM was +.0267 (−.0019 to +.0546). Reranking minus hybrid was −.0019 (−.0282 to +.0243). The last two intervals include zero. These are exploratory comparisons on one fixed corpus. The live path uses chunking, candidate limits and score blending. This test measures neither ANN performance nor answer quality.

```bash
cd apps/api
pip install -r requirements.lock.txt -r requirements.semantic.lock.txt rank-bm25==0.2.2
export PYTHONPATH=.
python scripts/fetch_semantic.py --scifact
OPENBLAS_NUM_THREADS=2 python benchmarks/scifact.py ~/.cache/nexus/minilm --rerank > /tmp/scifact.json
python benchmarks/check_results.py /tmp/scifact.json
```

The manual Retrieval evidence workflow runs the same comparison. It checks input identity and flags absolute metric drops above 0.01. That tolerance is an engineering guardrail, separate from the confidence intervals.

## Equal-duration keep-alive check

On December 19, two sequential 120-second runs on the same laptop used the same reader mix and database settings described above. The recorded revisions were 4bdf7d2 and fbc9936. The latter added a collaboration relay, disabled in both runs. Neither run exercised collaboration. The client ramp is included. The API processes and databases were restarted between runs. Other development work continued on the host.

| Keep-alive | Requests | Resets | Median | p95 | p99 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [5 s](evidence/paired-5/run_stats.csv) | 11,264 | 2 | 6 ms | 40 ms | 86 ms |
| [15 s](evidence/paired-15/run_stats.csv) | 11,307 | 0 | 6 ms | 37 ms | 82 ms |

Fifteen seconds remains the default. The test is short, has one observation per configuration and uses a fixed run order. It is insufficient to demonstrate a persistent change in failure probability.

## Local answer generation

[Reproduction script](../apps/api/benchmarks/generation.py) · [Recorded timings](evidence/generation.json)

A separate local check used Qwen3 4B Instruct (2507 Q4_K_M) through Ollama, MiniLM, the CPU cross-encoder and a fresh account per request. Each account received the same synthetic Zephyr document. One warm-up completed in 4.50 seconds. Four simultaneous questions then completed in 5.952, 6.663, 7.380 and 8.082 seconds respectively. All four answers contained the expected number 24 and each asynchronous analysis produced one claim. Registration, ingestion and polling for analysis are outside those durations.

The first answer delta arrived within two milliseconds of the done event because the server checks completed model output before chunking it. These are user-visible answer times, not model time to first token. This is a small functional concurrency test on a repeated question. It cannot establish sustained generation capacity or general factual accuracy.
