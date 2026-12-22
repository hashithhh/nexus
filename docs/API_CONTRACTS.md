# API Contracts (Phase 1)

> December 2026 update · [Job and model operations](OPERATIONS.md) · [Evaluation and failure drill](EVIDENCE.md) · [Answer recovery](SSE_PROTOCOL.md#recovery-of-completed-answers)
>
> PostgreSQL now stores leased ingestion and attribution jobs, plus per-turn usage. The Activity page reads GET /api/v1/jobs and GET /api/v1/agents/activity. Optional overlays add local semantic inference and monitoring. Older deployment and scope notes below predate this update.

Base URL: `http://localhost:8000`
API prefix: `/api/v1`
OpenAPI spec: [`http://localhost:8000/openapi.json`](http://localhost:8000/openapi.json)
Interactive docs: [`http://localhost:8000/docs`](http://localhost:8000/docs)

All request and response bodies are JSON. Authenticated endpoints require:

```
Authorization: Bearer <access_token>
```

## Error envelope

Every error response uses the same shape:

```json
{
  "error": {
    "code": "conflict",
    "message": "A user with that email already exists",
    "details": {}
  }
}
```

| HTTP | `code`              | Meaning                              |
|------|---------------------|--------------------------------------|
| 400  | `app_error`         | Generic business-rule failure        |
| 401  | `authentication_failed` | Missing/invalid/expired token     |
| 403  | `forbidden`         | Authenticated but lacks permission   |
| 404  | `not_found`         | Resource does not exist              |
| 409  | `conflict`          | Uniqueness / state conflict          |
| 422  | `validation_error`  | Request body failed validation       |
| 500  | `internal_error`    | Unhandled server error               |

## Rate limiting (Phase 7)

Requests are counted per identity in fixed one-minute windows — per user id
when a valid access token is present, otherwise per client IP. Three budgets:

| Bucket | Routes | Default / min | Setting |
|---|---|---|---|
| `agent` | `POST /agents/query`, `/agents/query/stream` | 20 | `RATE_LIMIT_AGENT_PER_MINUTE` |
| `auth` | `POST /auth/register`, `/auth/login` | 10 | `RATE_LIMIT_AUTH_PER_MINUTE` |
| `default` | everything else opted in | 120 | `RATE_LIMIT_PER_MINUTE` |

Exceeding a budget returns **429** with a `Retry-After` header:

```json
{ "error": { "code": "rate_limited", "message": "Too many requests. Please slow down.",
             "details": { "retry_after": 34, "limit": 20 } } }
```

Two operational properties worth knowing:

- **Fails open.** If Redis is unreachable the limiter allows the request rather
  than failing it — a limiter that takes the API down has made availability
  worse than having none.
- **Circuit-broken.** After a Redis failure the limiter stops trying for 30s.
  Without this, an outage would add a connection timeout to *every* request.
  The cost of an outage is therefore one slow request per cooldown, not per
  request, and limits are not enforced during that window.

Set `RATE_LIMIT_ENABLED=false` to disable entirely.

## Auth

### `POST /api/v1/auth/register`
Create a user account and immediately receive tokens.

**Request**
```json
{
  "email": "alice@example.com",
  "password": "SuperSecret-123",
  "full_name": "Alice",
  "role": "researcher"
}
```
**201 Response** — [`TokenResponse`](#tokenresponse)

Errors: `409 conflict` (email taken), `422 validation_error` (weak/bad password).

### `POST /api/v1/auth/login`
**Request**
```json
{ "email": "alice@example.com", "password": "SuperSecret-123" }
```
**200 Response** — [`TokenResponse`](#tokenresponse)

Errors: `401 authentication_failed`.

### `POST /api/v1/auth/refresh`
Exchange a refresh token for a new token pair.

**Request**
```json
{ "refresh_token": "<refresh_token>" }
```
**200 Response** — [`TokenPair`](#tokenpair)

Errors: `401 authentication_failed` (invalid/expired refresh token).

### `GET /api/v1/auth/me`
Return the authenticated user's profile. 🔒

**200 Response** — [`UserRead`](#userread)

### `POST /api/v1/auth/logout`
Stateless logout (client discards tokens). 🔒

**200 Response**
```json
{ "message": "Logged out" }
```

## Agents (Phase 4)

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/api/v1/agents/query` | 🔒 | Route + run a query, return the full response |
| POST | `/api/v1/agents/query/stream` | 🔒 | Stream the response as SSE v2 (see [SSE_PROTOCOL.md](SSE_PROTOCOL.md)) |

## Sessions (Phase 4)

Server-side conversation persistence. All routes are owner-scoped and 🔒.
Sessions are soft-deleted. Messages use the web client's storage shape
(camelCase, `createdAt` in epoch ms) for verbatim round-tripping. Assistant
turns additionally carry `serverMessageId` — the server's id for the turn,
which is what addresses the [attribution](#attribution-phase-6) API. The
message `id` is client-generated for offline-first sync and cannot be used
for that.

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/v1/sessions?limit&offset` | List sessions, newest-updated first |
| POST | `/api/v1/sessions` | Create (accepts a client `id`; idempotent, revives soft-deleted) |
| GET | `/api/v1/sessions/{id}` | Session with full ordered message history |
| PATCH | `/api/v1/sessions/{id}` | Rename / pin |
| DELETE | `/api/v1/sessions/{id}` | Soft-delete |
| GET | `/api/v1/sessions/{id}/messages?limit&offset` | Paginated messages |
| POST | `/api/v1/sessions/{id}/messages` | Replace history (`{ messages: [...] }`) |

## Documents (Phase 4)

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/v1/documents?limit&offset` | 🔒 List owner's documents with `chunk_count` (no chunk bodies) |
| POST | `/api/v1/documents/upload` | 🔒 Direct upload. The web app uses `/jobs/ingest` and falls back to this when the API has no queue. Ingest a PDF/TXT/MD (multipart, up to 16 MB; larger requests get 413); stores `size` + `page_count` in metadata |
| GET | `/api/v1/documents/{id}` | 🔒 One document with its chunks |
| DELETE | `/api/v1/documents/{id}` | 🔒 Delete document + chunks + embeddings |
| POST | `/api/v1/documents/search` | 🔒 Semantic chunk search |

## Attribution

The check behind one answer: a verdict for each claim, the source text that
decided it, and which passages the claim depends on. It runs after the answer,
so a read shortly after a turn returns 404 until the check lands. Treat that as
"not yet", not as an error.

Addressed by the **server's** turn id — the `message_id` on the SSE v2 envelope
(see [SSE_PROTOCOL.md](SSE_PROTOCOL.md)), which the web client persists as
`serverMessageId`. The synchronous `POST /api/v1/agents/query` also returns `message_id`. The client-generated message `id` will not work.

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/attribution/{message_id}` | 🔒 | Checked claims for one turn; owner-scoped (a foreign turn reads 404, not 403) |

`GET /api/v1/attribution/{message_id}` →

```json
{
  "run_id": "…", "message_id": "…", "status": "completed", "route": "documents",
  "query": "…", "answer": "…",
  "created_at": "2026-08-03T09:15:00+00:00", "completed_at": "2026-08-03T09:15:04+00:00",
  "claims": [
    {
      "claim_index": 0,
      "text": "The Zephyr panel reaches 24 percent efficiency.",
      "char_start": 0, "char_end": 47,
      "support_score": 0.82,
      "supported": true,
      "verdict": "supported",
      "checked_by": "entailment",
      "confidence": 0.98,
      "evidence": {
        "text": "The Zephyr solar panel reaches 24 percent efficiency.",
        "retrieval_id": "…", "chunk_id": "…", "document_id": "…",
        "filename": "solar.pdf", "page_start": 3, "page_end": 3
      },
      "sources": [
        {
          "retrieval_id": "…", "chunk_id": "…", "document_id": "…",
          "filename": "solar.pdf", "page_start": 3, "page_end": 3,
          "excerpt": "The Zephyr solar panel reaches 24 percent efficiency.",
          "rank": 0,
          "causal_score": 0.71,
          "necessity": 0.64,
          "sufficiency": 0.78
        }
      ]
    }
  ],
  "unsupported_claim_count": 0,
  "contradicted_claim_count": 0
}
```

`char_start`/`char_end` index into `answer`. `rank` is 0 for the strongest
source of that claim. `verdict` is `supported`, `contradicted` or `not_found`,
and `supported` is true only for the first. `unsupported_claim_count` includes
contradicted claims. `checked_by` is `entailment`, or `lexical` when the model
is not installed; a lexical check never returns `contradicted` or `evidence`.
Page fields are null for files without pages. `necessity` is the support lost when the
chunk is removed; `sufficiency` is the support it provides alone.

## Health & observability

| Method | Path        | Auth | Description                              |
|--------|-------------|------|------------------------------------------|
| GET    | `/health`   | —    | Liveness probe                           |
| GET    | `/ready`    | —    | Readiness probe (DB + Redis check)       |
| GET    | `/metrics`  | —    | Prometheus metrics (text/plain)          |

## Schemas

### `UserRead`
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "email": "alice@example.com",
  "full_name": "Alice",
  "role": "researcher",
  "is_active": true,
  "created_at": "2026-06-25T10:00:00Z",
  "last_login_at": "2026-06-25T10:05:00Z"
}
```

### `TokenResponse`
```json
{
  "access_token": "<jwt>",
  "refresh_token": "<jwt>",
  "token_type": "bearer",
  "expires_in": 1800,
  "user": { /* UserRead */ }
}
```

### `TokenPair`
```json
{
  "access_token": "<jwt>",
  "refresh_token": "<jwt>",
  "token_type": "bearer",
  "expires_in": 1800
}
```

## JWT structure

Access and refresh tokens are HS256-signed JWTs with these claims:

| Claim  | Meaning                                   |
|--------|-------------------------------------------|
| `sub`  | User UUID (subject)                       |
| `type` | `access` or `refresh`                     |
| `iat`  | Issued-at (UTC)                           |
| `exp`  | Expiry (UTC)                              |
| `jti`  | Unique token id (for future revocation)   |
| `scopes` | (access only) e.g. `["researcher"]`     |
| `email`, `role` | (access only) user context        |

Default lifetimes: access = 30 min, refresh = 7 days (configurable via env).
