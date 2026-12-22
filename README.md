# Nexus

Nexus answers questions about your documents and lets you open each claim to see which passages support it.

![Nexus chat with the document upload control and suggested research questions](docs/screenshots/workspace.png)

*Local production build with a test account.*

## Measured results

- **Finding evidence.** On [300 SciFact questions](docs/EVIDENCE.md#retrieval-quality), combining keyword search with MiniLM ranked relevant papers higher on average than keyword search alone. The comparison with MiniLM alone was inconclusive. The test ranked titles and abstracts. It didn’t measure the quality of generated answers.
- **Checking numbers.** The [offline quality gate](docs/EVIDENCE.md#quality-gate) accepted all 14 original sentences and flagged every changed number across 12 questions. These examples come from five short, invented documents where the answer usually fits in a single sentence.
- **Missing contradictions.** In a [fixed set of 40 claims](docs/EVIDENCE.md#claim-checker-blind-spots), the checker accepted 29 of 30 unsupported claims with hash embeddings and all 30 with MiniLM, including every negation and entity swap.
- **Handling a burst of uploads.** In a [local Kubernetes test](docs/EVIDENCE.md#kubernetes-and-keda), workers scaled from zero to four by the 22.5-second sample and completed all 100 jobs. The first run exposed a database lock that stalled uploads while workers saved documents. The repeat run needed no upload retries. This was a single local cluster.

## How Nexus checks an answer

1. **Find passages.** Nexus combines keyword and vector search across your documents. It uses recent chat history to interpret follow-up questions. When you ask about a document and search finds no relevant passage, the prompt asks the model to say so.
2. **Score each claim.** Nexus fits excerpts into the model’s input budget and uses those same excerpts for citations and review. After the answer arrives, a background worker splits it into claims, compares words and embeddings, and checks that the passages contain the numbers in each claim.
3. **Inspect a claim.** Open a highlighted sentence to see its strongest matching passage and how much the support score drops when Nexus removes that passage from the check. A high score can survive a change in meaning. Read the source to check who did what, when and to whom.

## Architecture

```text
Next.js chat ── HTTP ──→ FastAPI ──┬── PostgreSQL + pgvector ↔ workers
             ←── SSE ────┘          ├── Redis for caching and rate limits
                                   └── Hosted model, Ollama or model gateway
```

FastAPI sends progress updates and answer text to the browser through server-sent events (SSE). PostgreSQL stores documents, conversations, jobs and evidence. Each account has its own library. The optional gateway queues requests and can switch between Ollama and llama.cpp until the first token reaches the caller.

## Quick start

Install Docker with Compose. From the repository root, run `cp .env.example .env` and follow the [configuration guide](docs/OPERATIONS.md#configure-the-stack) to set the signing secret and choose hosted or local models. For the default hosted setup, start the stack with `docker compose up --build`.

Register at [localhost:3000](http://localhost:3000). In **Activity**, queue [Zephyr.txt](docs/demo/Zephyr.txt) for upload. Once it finishes, ask in **Chat** what efficiency the south field trial measured. Open **Why this answer** and look for “24 percent” in the report. Then ask about the north trial. Its results are unavailable. Check whether the answer preserves that distinction.

## Links

[Measurements and raw data](docs/EVIDENCE.md) · [Architecture](docs/ARCHITECTURE.md) · [Design decisions](docs/adr/) · [Roadmap](docs/ROADMAP.md)

[Development and testing](docs/OPERATIONS.md#local-development) · [Deployment](docs/DEPLOYMENT.md) · [Model gateway](apps/gateway/README.md) · [Kubernetes](deploy/helm/nexus/README.md)

[API contracts](docs/API_CONTRACTS.md) · [Streaming protocol](docs/SSE_PROTOCOL.md) · [Frontend design history](docs/NEXUS_FRONTEND_SPEC.md) · [Mobile view](docs/screenshots/mobile.png) · [Job history](docs/screenshots/activity.png)

Proprietary. All rights reserved.
