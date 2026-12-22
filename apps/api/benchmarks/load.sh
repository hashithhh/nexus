#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
out="${OUT:-/tmp/nexus-load}"
mkdir -p "$out"
password="$(python -c 'import secrets; print(secrets.token_hex(24))')"
db="$(docker run --rm -d -e POSTGRES_PASSWORD="$password" -p 127.0.0.1::5432 pgvector/pgvector:pg16)"
cleanup() {
  if [[ -n "${pid:-}" ]]; then kill "$pid" || true; wait "$pid" || true; fi
  docker stop "$db" >/dev/null
}
trap cleanup EXIT
port="$(docker port "$db" 5432/tcp | cut -d: -f2)"
export DATABASE_URL="postgresql+asyncpg://postgres:$password@127.0.0.1:$port/postgres"
export ENV=test JWT_SECRET="$password" CACHE_ENABLED=false RATE_LIMIT_ENABLED=false
export DATABASE_POOL_SIZE=10 DATABASE_MAX_OVERFLOW=0 EMBEDDING_PROVIDER=local
export REDIS_URL=redis://127.0.0.1:1/0 ACCESS_TOKEN_EXPIRE_MINUTES=90 VECTOR_BACKEND=pgvector
for attempt in {1..30}; do
  if docker exec "$db" pg_isready -h 127.0.0.1 -U postgres >/dev/null; then break; fi
  sleep 1
done
alembic upgrade head
export PORT="$(python -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])')"
uvicorn app.main:app --host 127.0.0.1 --port "$PORT" --timeout-keep-alive "${KEEPALIVE:-15}" --no-access-log >"$out/api.log" 2>&1 &
pid=$!
curl -fsS --retry 15 --retry-connrefused --retry-delay 1 "http://127.0.0.1:$PORT/health"
READER_TOKEN="$(python - <<'PY'
import httpx,os
with httpx.Client(base_url="http://127.0.0.1:"+os.environ["PORT"]+"/api/v1/") as c:
    r=c.post("auth/register",json={"email":"reader@example.com","password":"Load-Test-1234"})
    r.raise_for_status()
    token=r.json()["access_token"]
    c.headers["authorization"]="Bearer "+token
    for i in range(50):
        content=(f"Study {i} measured solar panel efficiency under cloud cover at {i+1} sites. "*12).encode()
        c.post("documents/upload",files={"file":(f"study-{i}.txt",content,"text/plain")}).raise_for_status()
    print(token)
PY
)"
export READER_TOKEN
git rev-parse HEAD >"$out/revision"
status=0
"${LOCUST:-locust}" -f benchmarks/load.py --host "http://127.0.0.1:$PORT" --headless --users "${USERS:-500}" --spawn-rate 25 --run-time "${DURATION:-30m}" --csv "$out/run" --only-summary || status=$?
curl -fsS "http://127.0.0.1:$PORT/metrics" >"$out/metrics.txt"
exit "$status"
