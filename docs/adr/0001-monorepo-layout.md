# ADR-0001: Monorepo with apps/ + packages/

Date: 2026-06-22
Status: Accepted. The `packages/*` workspace was removed by [ADR-0007](0007-generated-api-types.md).

## Context
The platform has a frontend (Next.js), a backend (FastAPI), and will grow shared
type definitions and generated clients. We need a layout that is easy to navigate
and that supports multiple independently deployable services.

## Decision
Use a single Git repository with this layout:
```
apps/web      # Next.js
apps/api      # FastAPI
packages/*    # shared TS code
infra/*       # deployment & observability
```

## Consequences
- One source of truth; shared types can be referenced across web/api.
- Docker Compose builds each app from its own Dockerfile at repo root.
- No monorepo tool (Turborepo/Nx) required at this scale; we keep it simple.
