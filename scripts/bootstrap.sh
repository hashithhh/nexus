#!/usr/bin/env bash
# Bootstrap a fresh dev environment for the Research Platform.
# Works on macOS/Linux. On Windows use Git Bash or WSL.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

say() { printf "\n\033[1;34m▶ %s\033[0m\n" "$1"; }

say "Copying .env.example -> .env (if missing)"
if [ ! -f .env ]; then
  cp .env.example .env
  # Replace the published example secret with a random one for this checkout.
  secret="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
  sed -i.bak "s|^JWT_SECRET=.*|JWT_SECRET=${secret}|" .env && rm -f .env.bak
fi

# ---------- Backend ----------
say "Setting up backend (apps/api)"
cd "$ROOT/apps/api"
if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
pip install --upgrade pip -q
pip install -c requirements.lock.txt -e ".[dev]" -q
say "Running backend tests"
pytest -q

# ---------- Frontend ----------
say "Setting up frontend (apps/web)"
cd "$ROOT/apps/web"
[ -d node_modules ] || npm install --no-audit --no-fund
say "Type-checking frontend"
npm run type-check

say "Done. Run:  docker compose up --build"
