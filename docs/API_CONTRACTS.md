# API Contracts (Phase 1)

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
