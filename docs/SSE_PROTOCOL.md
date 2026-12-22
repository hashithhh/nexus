# Nexus Streaming Protocol (SSE v2)

`POST /api/v1/agents/query/stream` returns a `text/event-stream`. Every
event is emitted live as the pipeline reaches each stage.

## Envelope

Each SSE frame is `event: <type>` plus a `data:` JSON body wrapped in a
consistent envelope:

```json
{
  "type": "tool_call",
  "timestamp": "2026-07-08T15:13:01.706133+00:00",
  "session_id": "166b4751-878b-4f2b-ae8d-f26ebca93670",
  "message_id": "0c7f7569-…",
  "payload": { "id": "retrieval", "tool": "hybrid_retrieval", "input": {} }
}
```

`session_id` echoes the client's `session_id` request field; `message_id`
is a server-generated id stable for the whole response. The frontend
parser unwraps `payload`.

## Request

```jsonc
{
  "query": "…",                 // required
  "session_id": "…",            // echoed in every envelope
  "history": [{ "role": "user", "content": "…" }],
  "model": "gpt-4o-mini",       // optional overrides
  "temperature": 0.7,
  "max_tokens": 1024
}
```

## Event types

Emitted in chronological order for a full run:

| `type` | When | Payload |
|---|---|---|
| `agent_start` | The research agent begins | `{ agent_name, model_used }` |
| `tool_call` | A tool starts (retrieval) | `{ id, tool, agent_name, input }` |
| `tool_result` | A tool finishes | `{ id, tool, output, duration_ms }` |
| `citation` | A document chunk grounds the answer | `{ source: { index, kind, document_id, chunk_id, filename, text, score, page_start, page_end } }`. The page fields are null for files without pages |
| `telemetry` | LLM completion done | `{ agent_name, duration_ms, token_count }` |
| `moderation` | Content-safety check ran | `{ action: "flagged"\|"blocked", categories }` — `blocked` is followed by `error` instead of `delta`/`done` |
| `agent_finish` | Agent run complete | `{ agent_name, duration_ms, token_count }` |
| `delta` | Response text chunk | `{ text }` (many, in order) |
| `error` | Mid-stream failure | `{ message }` (HTTP is already 200) |
| `done` | Stream complete | `{ usage: { total_tokens } }` |

## Delivery notes

Pipeline-stage events (`tool_call`, `citation`, …) stream
live via an async queue while the agent works. Response text is chunked
into `delta` events once the LLM completion returns (the provider call is
a single completion, not a token stream). Cancellation: the client aborts
the `fetch`; the server cancels the pipeline task on disconnect.

## Recovery of completed answers

Set STREAM_REPLAY_SECONDS to 1–300 with Redis caching enabled to retain up to 131,072 characters of a completed answer per message. Default zero disables this. Client recovery starts only after a complete delta and attempts one authenticated GET to `/api/v1/agents/query/stream/{message_id}?after=N`. N counts complete delta frames already delivered, independent of Unicode length. The result contains remaining deltas and done. A different account, missing entry, expired entry or out-of-range cursor returns 404. Recovery never repeats the original POST. Disconnects before completion can still cancel the pipeline.
