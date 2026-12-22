#!/usr/bin/env bash
# Exercise actual pgvector migrations, retrieval and background capture in an
# isolated database. The model and embeddings require no network credentials.
set -euo pipefail
cd "$(dirname "$0")/.."
password="$(python -c 'import secrets; print(secrets.token_hex(24))')"
container="$(docker run --rm -d -e POSTGRES_PASSWORD="$password" -p 127.0.0.1::5432 pgvector/pgvector:pg16)"
trap 'docker stop "$container" >/dev/null' EXIT
port="$(docker port "$container" 5432/tcp | cut -d: -f2)"
export DATABASE_URL="postgresql+asyncpg://postgres:$password@127.0.0.1:$port/postgres"
export ENV=test JWT_SECRET="$password" CACHE_ENABLED=false RATE_LIMIT_ENABLED=false
export JOB_LEASE_SECONDS=5
export DATABASE_POOL_SIZE=2 DATABASE_MAX_OVERFLOW=0 EMBEDDING_PROVIDER=local
export ATTRIBUTION_ENABLED=true RAG_RERANKER_ENABLED=false
for attempt in {1..30}; do
  if docker exec "$container" pg_isready -h 127.0.0.1 -U postgres >/dev/null; then break; fi
  sleep 1
done
alembic upgrade 0017_job_events
sql() { docker exec "$container" psql -U postgres -At -v ON_ERROR_STOP=1 -c "$1"; }
sql "INSERT INTO memories(id,memory_type,content,memory_metadata) VALUES(gen_random_uuid(),'test','round-trip','{}')"
sql "INSERT INTO retrieval_weight_sets(id,version) VALUES(gen_random_uuid(),42)"
alembic upgrade head
test "$(sql 'SELECT content FROM legacy_memories')" = round-trip
alembic downgrade 0017_job_events
test "$(sql 'SELECT content FROM memories')" = round-trip
test "$(sql 'SELECT version FROM retrieval_weight_sets')" = 42
alembic upgrade head
# Tests whose behaviour depends on PostgreSQL itself (raw SQL, jsonb, pgvector).
NEXUS_TEST_POSTGRES_URL="$DATABASE_URL" python -m pytest -m postgres -q -p no:cacheprovider
PYTHONPATH=. python scripts/attribution_smoke.py
