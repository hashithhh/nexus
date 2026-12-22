# ADR-0007: Generate frontend API types from the backend's OpenAPI schema

Date: 2026-12-21
Status: Accepted. Supersedes the `packages/*` parts of ADR-0001 and ADR-0003.

## Context
The frontend described API responses in a hand-written `apps/web/src/lib/api-types.ts`,
and two workspace packages (`@research/ts-types`, `@research/api-contracts`) were meant
to share them. Nothing imported either package, and the hand-written types had drifted:
the admin export type was missing three fields the API returned (`activity`, `jobs`,
`archived_memories`). Nothing would have caught that, because TypeScript checked the
frontend only against its own description of the API.

## Decision
- The backend's OpenAPI schema is the contract. `python scripts/export_openapi.py`
  writes it to `apps/api/openapi.json`, which is committed so that every contract change
  shows up in review as a diff.
- `npm run gen:api` in `apps/web` runs `openapi-typescript` on that file and writes
  `src/lib/api-schema.gen.ts`, also committed. The web Docker image builds from
  `apps/web` alone, so it needs the generated file in that directory.
- `api-types.ts` contains only aliases into the generated types.
- Every API schema inherits `APIModel`, which sets Pydantic's
  `json_schema_serialization_defaults_required`. A defaulted field is always present
  in a response, so response types mark it required, and request types keep it
  optional.
- Drift fails CI twice. `tests/test_openapi_contract.py` fails when the app and the
  committed schema differ. Frontend CI regenerates the TypeScript and fails on any
  diff. The same test also fails when a 2xx JSON route has no response schema.
- `packages/` is removed. Both packages were unused placeholders.

## Consequences
- Changing a response model takes two commands, and CI names both.
- Streaming and file-download routes document their real media types
  (`text/event-stream`, `text/markdown`). The generated client therefore never
  presents them as JSON.
- The frontend still parses SSE events by hand (`lib/api-client.ts`), because
  OpenAPI cannot describe the event payloads. `docs/SSE_PROTOCOL.md` remains the
  contract for them.
