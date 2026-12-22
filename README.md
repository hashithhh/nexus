# Nexus

Sole developer: Hashith Alakunta.

[![Backend CI](https://github.com/hashithhh/nexus/actions/workflows/backend.yml/badge.svg)](https://github.com/hashithhh/nexus/actions/workflows/backend.yml) [![Frontend CI](https://github.com/hashithhh/nexus/actions/workflows/frontend.yml/badge.svg)](https://github.com/hashithhh/nexus/actions/workflows/frontend.yml)

Ask questions about your documents, then see which sentences of the answer the documents support.

![An answer in Nexus with each sentence checked against its source](docs/screenshots/answer.png)

*A real answer from a local 4B model about the two sample PDFs in this repository.*

## What it does

1. **Finds the passages.** Upload PDF, text or Markdown files. Nexus combines keyword and meaning-based search and gives the model the best passages.
2. **Answers with sources.** Every citation opens the passage, with its page number.
3. **Checks its own answer.** A background worker compares each sentence with the passages. It marks the sentence as supported, not confirmed or a possible conflict, and quotes the source text that decided it.

It runs with hosted models, or fully on your own machine.

## Results

| Question | Result | Test |
| --- | --- | --- |
| Does it catch false claims? | **37 of 40** flagged. The earlier word-matching checker flagged 9. | [80 claims](docs/EVIDENCE.md#claim-checks), written before the checker ran on them |
| Can you trust "supported"? | **88%** of accepted scientific claims were right, up from 51% | [340 expert-labelled pairs](docs/EVIDENCE.md#claim-checks) from SciFact |
| Do follow-up questions work? | **20 of 20** answered. Five failed before a search fix. | [Local 4B model](docs/EVIDENCE.md#follow-up-questions) on short documents |
| Does it work on long documents? | The right passage was found for **19 of 19** questions, and 17 answers were correct | [Five licences](docs/EVIDENCE.md#long-documents), 17,700 words, same model |
| Does it recover from a crash? | A second worker finished the job of a worker that was killed | [Recovery drill](docs/EVIDENCE.md#worker-crash-recovery) |
| Does it scale with load? | Workers went from 0 to 4 and finished all 100 uploads | [Local Kubernetes run](docs/EVIDENCE.md#kubernetes-and-keda) |

The checker is cautious. It leaves many correct rewordings as "not confirmed", and some conflict flags are wrong, so it always shows the source. [Known limits](docs/ROADMAP.md#known-limits)

## Architecture

```text
Next.js ── HTTP ──→ FastAPI ──┬── PostgreSQL + pgvector ←── workers
        ←── SSE ────┘         ├── Redis (cache, rate limits)   ingest files
                              └── OpenAI, Anthropic or         check claims
                                  model gateway → Ollama, llama.cpp
```

- **One database.** PostgreSQL holds documents, vectors and the job queue, so a job and its result commit together.
- **Background work.** Uploads and claim checks go to a queue, so a page never waits for them. If a worker dies, its lease expires and another worker takes the job.
- **Small models on the CPU.** Search, reranking and claim checks use ONNX models with pinned hashes. No GPU is needed for them.
- **Model gateway.** It queues requests and switches to another backend until the first token arrives.

[Architecture](docs/ARCHITECTURE.md) · [Design decisions](docs/adr/)

## Code

| Folder | Contents |
| --- | --- |
| [`apps/api`](apps/api) | FastAPI service, background workers, search, claim checks and [evaluations](apps/api/evals) |
| [`apps/web`](apps/web) | Next.js app, with Playwright tests |
| [`apps/gateway`](apps/gateway) | Model gateway |
| [`deploy/helm`](deploy/helm/nexus) | Kubernetes chart with KEDA scaling |

Every pull request runs the tests, type checks, image builds and an answer quality check that needs no model. A drop below the saved results fails the build.

## Try it

You need Docker.

```bash
cp .env.example .env      # set JWT_SECRET, and OPENAI_API_KEY for hosted answers
docker compose up --build
```

Open [localhost:3000](http://localhost:3000), create an account and choose **Try the samples**. Nexus adds two short PDFs that disagree about the same product and asks about them. To keep everything on your machine, use [local generation](docs/OPERATIONS.md#local-generation).

## More

[Evidence and raw data](docs/EVIDENCE.md) · [Run and develop](docs/OPERATIONS.md) · [Deploy](docs/DEPLOYMENT.md) · [Kubernetes](deploy/helm/nexus/README.md) · [Model gateway](apps/gateway/README.md) · [API](docs/API_CONTRACTS.md) · [Streaming protocol](docs/SSE_PROTOCOL.md) · [Roadmap](docs/ROADMAP.md)

Copyright Hashith Alakunta. All rights reserved. The code is public to read. Ask before you reuse it.
