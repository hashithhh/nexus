# ADR-0003: Turborepo for monorepo orchestration

Date: 2026-06-25
Status: Accepted. The `packages/*` workspace was removed by [ADR-0007](0007-generated-api-types.md).

## Context
The monorepo has multiple workspaces (Next.js frontend, FastAPI backend, shared
TS types, and an API contracts placeholder). We need a task runner that can:

- Run `build`, `lint`, `test`, `type-check` across all packages with correct
  dependency ordering (shared types must build before the web app).
- Cache task outputs to speed up repeated runs.
- Keep per-package scripts platform-portable (the Python backend uses `ruff` /
  `pytest` on PATH rather than hardcoded venv paths so CI and local dev both work).

## Decision
Adopt **Turborepo** as the monorepo task runner.

- Root `package.json` declares `workspaces: ["apps/*", "packages/*"]`.
- `turbo.json` defines `build`, `dev`, `lint`, `test`, `type-check`, `clean`.
- `build` declares `outputs: [".next/**", "dist/**"]` (relative to each package).
- The Python backend exposes the standard script names (`build`, `lint`, `test`,
  `type-check`) via a thin `package.json` so turbo can orchestrate it alongside
  Node packages; the Python tooling itself stays in `pyproject.toml`.

## Consequences
- One command at the root: `npm run build`, `npm test`, `npm run lint`, etc.
- `@research/ts-types` builds before `research-web` (declared via `^build`).
- Turbo caching speeds up CI once remote caching is enabled.
- Windows/Unix portability is preserved because the Python scripts call tools by
  name (the venv is activated locally; CI installs the tools globally).
