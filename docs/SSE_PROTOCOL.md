# Nexus Streaming Protocol (SSE v2)

`POST /api/v1/agents/query/stream` returns a `text/event-stream`. Every
event is emitted live as the multi-agent pipeline reaches each stage.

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
parser unwraps `payload`; older flat events (no envelope) still parse.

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
| `reasoning` | Router picks an agent | `{ text }` — routing signals + choice |
| `agent_start` | Chosen agent begins | `{ agent_name, model_used }` |
| `tool_call` | A tool starts (retrieval, memory write) | `{ id, tool, agent_name, input }` |
| `tool_result` | A tool finishes | `{ id, tool, output, duration_ms }` |
| `citation` | A document chunk grounds the answer | `{ source: { index, kind, document_id, chunk_id, filename, text, score } }` |
| `context_update` | Memories recalled | `{ message }` |
| `source` | A recalled memory | `{ source: { kind: "memory", text, score } }` |
| `telemetry` | LLM completion done | `{ agent_name, duration_ms, token_count }` |
| `moderation` | Content-safety check ran (Phase 9) | `{ action: "flagged"\|"blocked", categories }` — `blocked` is followed by `error` instead of `delta`/`done` |
| `agent_finish` | Agent run complete | `{ agent_name, duration_ms, token_count }` |
| `delta` | Response text chunk | `{ text }` (many, in order) |
| `error` | Mid-stream failure | `{ message }` (HTTP is already 200) |
| `done` | Stream complete | `{ usage: { total_tokens } }` |

### Frontend aliases

The client normalizer (`apps/web/src/lib/api-client.ts`) maps synonyms so
the UI is agnostic to backend naming:

- `reasoning` → `thinking` (reasoning disclosure)
- `context_update` → `agent_update` (status line)
- `telemetry` → `agent_finish` (run telemetry)
- `citation` → `source` (citation chip + source card)
- `message_delta` → `delta`
- `meta` → `agent_start` (legacy v1 compatibility)

## Backward compatibility

The v1 protocol (`meta` / `delta` / `done` / `error`, flat bodies) still
parses: `meta` aliases to `agent_start`, and a missing `payload` envelope
is read as a flat event. A client built for v2 degrades cleanly against a
v1 backend — it simply receives fewer event kinds.

## Delivery notes

Pipeline-stage events (`reasoning`, `tool_call`, `citation`, …) stream
live via an async queue while the agent works. Response text is chunked
into `delta` events once the LLM completion returns (the provider call is
a single completion, not a token stream). Cancellation: the client aborts
the `fetch`; the server cancels the pipeline task on disconnect.
